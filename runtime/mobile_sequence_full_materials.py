"""Bounded passive material closures, separate from executable registries.

Import preserves bytes and declared exact dependencies, never approvals, grants,
catalog registration, SDK connections or execution. Capture reads owned frozen
material only; unknown dependencies are errors rather than invented contents.
"""
from contextlib import closing
import ast
import base64
import hashlib
import io
import json
import os
from pathlib import PurePosixPath
import re
import sqlite3
import sys
import unicodedata
from uuid import uuid4
import zipfile

from core.beichen_hub.contracts import ProtocolNodeType, sequence_canonical_hash
from core.beichen_hub.errors import HubRuntimeError


FORMAT = "android_sequence_full_materials_v1"
MAX_FILES = 255
MAX_MEMBERS = 128
MAX_FILE_BYTES = 2 * 1024 * 1024
MAX_TOTAL_BYTES = 8 * 1024 * 1024
MAX_MANIFEST_BYTES = 256 * 1024
MAX_IMPORT_WIRE_BYTES = 12 * 1024 * 1024
SNAPSHOT_PATTERN = r"^seqmaterials_[0-9a-f]{64}$"
_HASH = re.compile(r"^[0-9a-f]{64}$")
_MEMBER = re.compile(r"^[A-Za-z0-9_-]{1,96}$")
_KINDS = frozenset({"protocol", "tool", "script", "skill", "mcp", "runtime"})


def authoring_schemas():
    text = {"type": "string", "minLength": 1, "maxLength": 512}
    file = {"type": "object", "properties": {"path": text,
        "content_utf8": {"type": "string", "maxLength": MAX_FILE_BYTES},
        "content_base64": {"type": "string", "maxLength": (MAX_FILE_BYTES + 2) // 3 * 4}},
        "required": ["path"], "additionalProperties": False,
        "oneOf": [{"required": ["content_utf8"], "maxProperties": 2},
            {"required": ["content_base64"], "maxProperties": 2}]}
    snapshot = {"type": "string", "pattern": SNAPSHOT_PATTERN, "maxLength": 77}
    operations = {
        "materials_import": {"type": "object", "properties": {"manifest": {"type": "object"},
            "files": {"type": "array", "minItems": 1, "maxItems": MAX_FILES, "items": file}},
            "required": ["manifest", "files"], "additionalProperties": False},
        "materials_inspect": {"type": "object", "properties": {"snapshot_id": snapshot, "path": text,
            "offset": {"type": "integer", "minimum": 0, "maximum": MAX_FILE_BYTES},
            "limit": {"type": "integer", "minimum": 1, "maximum": 4096}},
            "required": ["snapshot_id"], "additionalProperties": False},
        "materials_export": {"type": "object", "properties": {"snapshot_id": snapshot,
            "filename": {"type": "string", "minLength": 1, "maxLength": 120}},
            "required": ["snapshot_id"], "additionalProperties": False},
        "materials_capture": {"type": "object", "properties": {"protocol_id": text, "version": text,
            "definition_hash": {"type": "string", "pattern": _HASH.pattern}, "owner_ref": text,
            "owner_version": text, "capability_id": text}, "additionalProperties": False,
            "oneOf": [{"required": ["protocol_id", "version", "definition_hash"], "maxProperties": 3},
                {"required": ["owner_ref", "owner_version"], "maxProperties": 2},
                {"required": ["capability_id"], "maxProperties": 1}]},
    }
    return operations


def _reject(suffix):
    raise HubRuntimeError("mobile.sequence.materials." + suffix,
        "Passive material snapshot rejected: " + suffix + ". No material was executed or registered.")


def _json(value):
    try:
        raw = json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False,
            separators=(",", ":")).encode("utf-8")
    except (ValueError, TypeError, UnicodeError):
        _reject("json_invalid")
    return raw


def _path(value):
    try:
        value.encode("utf-8") if isinstance(value, str) else None
    except UnicodeError:
        _reject("path_invalid")
    if (not isinstance(value, str) or not value or len(value.encode("utf-8")) > 512
            or len(value.split("/")) > 8 or any(char in value for char in "\\:\x00")
            or any(ord(char) < 32 for char in value) or unicodedata.normalize("NFC", value) != value
            or any(not part or part in {".", ".."} or part.endswith((" ", "."))
                or len(part.encode("utf-8")) > 120 for part in value.split("/"))):
        _reject("path_invalid")
    return value


def _files(values):
    if not isinstance(values, list) or not 1 <= len(values) <= MAX_FILES:
        _reject("files_invalid")
    files, folded, size = {}, set(), 0
    for item in values:
        if not isinstance(item, dict) or set(item) not in ({"path", "content_utf8"}, {"path", "content_base64"}):
            _reject("file_encoding_invalid")
        path = _path(item["path"])
        if path.casefold() in folded:
            _reject("path_collision")
        try:
            if "content_utf8" in item:
                if not isinstance(item["content_utf8"], str):
                    _reject("file_encoding_invalid")
                raw = item["content_utf8"].encode("utf-8")
            else:
                text = item["content_base64"]
                if not isinstance(text, str) or len(text) > (MAX_FILE_BYTES + 2) // 3 * 4:
                    _reject("file_encoding_invalid")
                raw = base64.b64decode(text, validate=True)
                if base64.b64encode(raw).decode("ascii") != text:
                    _reject("file_encoding_invalid")
        except (ValueError, TypeError, UnicodeError):
            _reject("file_encoding_invalid")
        size += len(raw)
        if len(raw) > MAX_FILE_BYTES or size > MAX_TOTAL_BYTES:
            _reject("material_budget_exceeded")
        folded.add(path.casefold())
        files[path] = raw
    for path in folded:
        if any("/".join(path.split("/")[:end]) in folded for end in range(1, len(path.split("/")))):
            _reject("path_collision")
    return files


def _manifest(value, files):
    if (not isinstance(value, dict) or set(value) != {"format", "root", "members", "files"}
            or value["format"] != FORMAT or len(_json(value)) > MAX_MANIFEST_BYTES
            or not isinstance(value["members"], list) or not 1 <= len(value["members"]) <= MAX_MEMBERS
            or not isinstance(value["files"], list) or len(value["files"]) != len(files)
            or not isinstance(value["root"], str)):
        _reject("manifest_invalid")
    declared = {}
    for row in value["files"]:
        if (not isinstance(row, dict) or set(row) != {"path", "size_bytes", "sha256"}
                or type(row["size_bytes"]) is not int or not isinstance(row["sha256"], str)
                or _HASH.fullmatch(row["sha256"]) is None):
            _reject("file_manifest_invalid")
        path = _path(row["path"])
        if path in declared or path not in files or row["size_bytes"] != len(files[path]) or row["sha256"] != hashlib.sha256(files[path]).hexdigest():
            _reject("file_manifest_mismatch")
        declared[path] = row
    if set(declared) != set(files):
        _reject("closure_member_missing")
    members, used = {}, set()
    for row in value["members"]:
        if (not isinstance(row, dict) or set(row) != {"member_id", "kind", "source_ref", "source_version",
                "definition_path", "files", "dependencies"}
                or not isinstance(row["member_id"], str) or _MEMBER.fullmatch(row["member_id"]) is None
                or row["member_id"] in members or not isinstance(row["kind"], str) or row["kind"] not in _KINDS
                or any(not isinstance(row[key], str) or not 1 <= len(row[key]) <= 512
                    for key in ("source_ref", "source_version"))
                or not isinstance(row["files"], list) or not row["files"]
                or any(not isinstance(path, str) for path in row["files"])
                or len(set(row["files"])) != len(row["files"])
                or not isinstance(row["dependencies"], list)
                or any(not isinstance(identifier, str) for identifier in row["dependencies"])
                or len(set(row["dependencies"])) != len(row["dependencies"])
                or row["definition_path"] not in row["files"]):
            _reject("member_manifest_invalid")
        if any(path not in files for path in row["files"]):
            _reject("closure_member_missing")
        used.update(row["files"])
        members[row["member_id"]] = {**row, "files": sorted(row["files"]),
            "dependencies": sorted(row["dependencies"])}
    if value["root"] not in members or used != set(files):
        _reject("closure_member_missing")
    for row in members.values():
        if any(identifier not in members or identifier == row["member_id"] for identifier in row["dependencies"]):
            _reject("dependency_unresolved")
    visited, active = set(), set()

    def visit(identifier):
        if identifier in active:
            _reject("dependency_cycle")
        if identifier not in visited:
            active.add(identifier)
            for dependency in members[identifier]["dependencies"]:
                visit(dependency)
            active.remove(identifier)
            visited.add(identifier)
    visit(value["root"])
    if visited != set(members):
        _reject("closure_member_unused")
    # Canonical ordering makes a byte-identical closure independent of input order.
    return {"format": FORMAT, "root": value["root"],
        "members": [members[key] for key in sorted(members)], "files": [declared[key] for key in sorted(declared)]}


class MobileSequenceFullMaterials:
    def __init__(self, provider):
        self.provider = provider
        self.path = provider.host.app.project_root / "runtime_state/beichen_hub/sequence_material_snapshots.sqlite3"

    def _database(self):
        for parent in self.path.parents:
            if parent == self.provider.host.app.project_root:
                break
            if parent.is_symlink():
                _reject("retained_snapshot_store_unavailable")
        if self.path.is_symlink():
            _reject("retained_snapshot_store_unavailable")
        if self.path.exists():
            with self.path.open("rb") as stream:
                if self.path.stat().st_size < 100 or stream.read(16) != b"SQLite format 3\x00":
                    _reject("retained_snapshot_store_unavailable")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.path, timeout=10)
        try:
            db.execute("CREATE TABLE IF NOT EXISTS material_snapshots (snapshot_id TEXT PRIMARY KEY, manifest_json TEXT NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS material_snapshot_files (snapshot_id TEXT NOT NULL, path TEXT NOT NULL, content BLOB NOT NULL, PRIMARY KEY(snapshot_id,path))")
        except Exception:
            db.close()
            raise
        return db

    @staticmethod
    def _retained_files(db, identifier):
        sizes = db.execute("SELECT length(CAST(path AS BLOB)),length(content),typeof(path),typeof(content) "
            "FROM material_snapshot_files WHERE snapshot_id=? LIMIT ?", (identifier, MAX_FILES + 1)).fetchall()
        if (not 1 <= len(sizes) <= MAX_FILES or any(type(path_size) is not int or not 1 <= path_size <= 512
                or type(size) is not int or not 0 <= size <= MAX_FILE_BYTES or path_type != "text" or data_type != "blob"
                for path_size, size, path_type, data_type in sizes) or sum(item[1] for item in sizes) > MAX_TOTAL_BYTES):
            _reject("retained_snapshot_invalid")
        return dict(db.execute("SELECT path,content FROM material_snapshot_files WHERE snapshot_id=?", (identifier,)))

    def import_snapshot(self, manifest, files):
        files = _files(files)
        manifest = _manifest(manifest, files)
        raw = _json(manifest)
        identifier = "seqmaterials_" + hashlib.sha256(raw).hexdigest()
        with closing(self._database()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            previous = db.execute("SELECT CASE WHEN typeof(manifest_json)='text' "
                "AND length(CAST(manifest_json AS BLOB))<=? THEN manifest_json END "
                "FROM material_snapshots WHERE snapshot_id=?", (MAX_MANIFEST_BYTES, identifier)).fetchone()
            if previous is None:
                db.execute("INSERT INTO material_snapshots VALUES (?,?)", (identifier, raw.decode("utf-8")))
                db.executemany("INSERT INTO material_snapshot_files VALUES (?,?,?)",
                    ((identifier, path, data) for path, data in sorted(files.items())))
            else:
                retained = self._retained_files(db, identifier)
                if previous[0] != raw.decode("utf-8") or retained != files:
                    _reject("retained_snapshot_invalid")
        return self._summary(identifier, manifest)

    @staticmethod
    def _summary(identifier, manifest):
        return {"snapshot_id": identifier, "manifest_sha256": identifier[len("seqmaterials_"):],
            "format": FORMAT, "member_count": len(manifest["members"]), "file_count": len(manifest["files"]),
            "size_bytes": sum(item["size_bytes"] for item in manifest["files"]),
            "execution_trust": False, "registered": False, "untrusted_content": True,
            "permissions_transferred": False, "external_source_availability": "not_inferred"}

    def read(self, identifier):
        if not isinstance(identifier, str) or re.fullmatch(SNAPSHOT_PATTERN, identifier) is None:
            _reject("snapshot_id_invalid")
        with closing(self._database()) as db:
            db.execute("BEGIN")
            size = db.execute("SELECT length(CAST(manifest_json AS BLOB)),typeof(manifest_json) "
                "FROM material_snapshots WHERE snapshot_id=?", (identifier,)).fetchone()
            if size is None:
                _reject("snapshot_unavailable")
            if type(size[0]) is not int or not 1 <= size[0] <= MAX_MANIFEST_BYTES or size[1] != "text":
                _reject("retained_snapshot_invalid")
            row = db.execute("SELECT manifest_json FROM material_snapshots WHERE snapshot_id=?", (identifier,)).fetchone()
            files = self._retained_files(db, identifier)
        try:
            actual = _files([{"path": path, "content_base64": base64.b64encode(data).decode("ascii")} for path, data in files.items()])
            manifest = _manifest(json.loads(row[0]), actual)
            if "seqmaterials_" + hashlib.sha256(_json(manifest)).hexdigest() != identifier:
                _reject("retained_snapshot_invalid")
        except Exception:
            _reject("retained_snapshot_invalid")
        return manifest, actual

    def inspect(self, identifier, *, path=None, offset=0, limit=4096):
        if type(offset) is not int or not 0 <= offset <= MAX_FILE_BYTES or type(limit) is not int or not 1 <= limit <= 4096:
            _reject("page_invalid")
        manifest, files = self.read(identifier)
        result = self._summary(identifier, manifest)
        if path is None:
            result["manifest"] = manifest
        else:
            _path(path)
            if path not in files:
                _reject("file_unavailable")
            raw = files[path]
            result.update(path=path, offset=offset, content_base64=base64.b64encode(raw[offset:offset + limit]).decode("ascii"),
                next_offset=offset + limit if offset + limit < len(raw) else None, size_bytes=len(raw),
                sha256=hashlib.sha256(raw).hexdigest())
        return result

    def archive(self, identifier):
        manifest, files = self.read(identifier)
        sink = io.BytesIO()
        with zipfile.ZipFile(sink, "w", compression=zipfile.ZIP_STORED) as archive:
            for path, data in [("snapshot_manifest.json", _json(manifest)),
                    *(("materials/" + path, data) for path, data in sorted(files.items()))]:
                info = zipfile.ZipInfo(path, date_time=(1980, 1, 1, 0, 0, 0))
                info.external_attr = 0o100444 << 16
                archive.writestr(info, data)
        return sink.getvalue()

    def export(self, identifier, context, *, filename="sequence-materials.zip"):
        from mobile_document_capabilities import MobileDocumentProvider
        if (not isinstance(filename, str) or not 1 <= len(filename) <= 120 or "/" in filename or "\\" in filename
                or any(ord(char) < 32 for char in filename) or not filename.endswith(".zip")):
            _reject("filename_invalid")
        providers = [item for item in self.provider.host.app.capability_registry._providers
            if type(item) is MobileDocumentProvider and item.host is self.provider.host]
        if len(providers) != 1:
            _reject("document_delivery_unavailable")
        documents = providers[0].files
        from mobile_workspace_documents import WorkspaceDocumentFiles
        if isinstance(documents, WorkspaceDocumentFiles):
            # Execution material is software-owned; only its outgoing snapshot is exposed.
            documents = documents.legacy
        expected = self.provider.host.app.project_root / "documents"
        if documents.root != expected.absolute() or not documents.supported():
            _reject("document_delivery_unavailable")
        raw = self.archive(identifier)
        source, stage = "sequence_materials_" + uuid4().hex + ".zip", ".sequence_materials_" + uuid4().hex
        with documents.directory(()) as descriptor:
            created = False
            try:
                self.provider.host.governance.authorize(self.provider.scope, action="mobile.sequence.materials.export")
                if context.is_cancelled():
                    _reject("cancelled")
                handle = os.open(stage, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
                    0o600, dir_fd=descriptor)
                created = True
                with os.fdopen(handle, "wb") as stream:
                    stream.write(raw)
                    stream.flush()
                    os.fsync(stream.fileno())
                if context.is_cancelled():
                    _reject("cancelled")
                documents._publish(descriptor, stage, source)
            finally:
                if created:
                    try:
                        os.unlink(stage, dir_fd=descriptor)
                    except FileNotFoundError:
                        pass
        output = documents.invoke("deliver_file", {"path": source, "filename": filename,
            "media_type": "file"}, cancelled=context.is_cancelled)
        return {**output, "snapshot_id": identifier, "execution_trust": False, "registered": False,
            "permissions_transferred": False}

    def capture(self, arguments, context):
        capture = _Capture(self.provider, context)
        with self.provider.activation_owner.store.lock:
            if "protocol_id" in arguments:
                root = capture.protocol((arguments["protocol_id"], arguments["version"], arguments["definition_hash"]))
            elif "owner_ref" in arguments:
                managed = self.provider.managed_nodes
                if managed is None:
                    _reject("owner_unavailable")
                resolved = managed.resolve_tool_binding(arguments["owner_ref"])
                if resolved is None or resolved.owner_version != arguments["owner_version"]:
                    _reject("owner_version_changed")
                binding = managed._binding_history.get(arguments["owner_ref"])
                if binding is None:
                    _reject("owner_exact_version_unavailable")
                root = capture.interface(arguments["owner_ref"], binding=binding)
            else:
                root = capture.tool(arguments["capability_id"])
        manifest = {"format": FORMAT, "root": root, "members": list(capture.members.values()),
            "files": [{"path": path, "size_bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}
                for path, raw in capture.files.items()]}
        return self.import_snapshot(manifest, [{"path": path, "content_base64": base64.b64encode(raw).decode("ascii")}
            for path, raw in capture.files.items()])


class _Capture:
    def __init__(self, provider, context):
        self.provider, self.context, self.app, self.store = provider, context, provider.host.app, provider.activation_owner.store
        self.members, self.files, self.active = {}, {}, set()
        self.catalog = self.app.capability_registry.snapshot(context.work_mode, context.control_mode)

    def member(self, kind, reference, version, files, dependencies=()):
        identifier = kind + "_" + hashlib.sha256(_json([reference, version])).hexdigest()[:32]
        prefixed = {identifier + "/" + _path(path): data for path, data in files.items()}
        body = {"member_id": identifier, "kind": kind, "source_ref": reference, "source_version": version,
            "definition_path": identifier + "/definition.json", "files": sorted(prefixed), "dependencies": sorted(set(dependencies))}
        if identifier in self.members and (self.members[identifier] != body or any(self.files.get(path) != raw for path, raw in prefixed.items())):
            _reject("source_version_collision")
        self.members[identifier] = body
        self.files.update(prefixed)
        if len(self.members) > MAX_MEMBERS or len(self.files) > MAX_FILES or sum(map(len, self.files.values())) > MAX_TOTAL_BYTES:
            _reject("material_budget_exceeded")
        return identifier

    def runtime(self, reference, body):
        return self.member("runtime", reference, sequence_canonical_hash(body), {"definition.json": _json({
            **body, "runtime_requirement_only": True, "execution_authority": False})})

    def python_requirements(self, files):
        modules = {}
        packages = {"yichen_frozen_candidate"}
        for path, raw in files.items():
            if path.endswith(".py"):
                parts = list(PurePosixPath(path).with_suffix("").parts)
                if parts[-1] == "__init__":
                    parts.pop()
                name = ".".join(["yichen_frozen_candidate", *parts])
                modules[name] = path
                packages.update(".".join(name.split(".")[:end]) for end in range(1, len(name.split("."))))
        requirements = set()
        for module, path in modules.items():
            try:
                tree = ast.parse(files[path].decode("utf-8"), filename=path)
            except (ValueError, UnicodeError, SyntaxError):
                _reject("python_material_invalid")
            for node in ast.walk(tree):
                if isinstance(node, ast.Call):
                    name = node.func.id if isinstance(node.func, ast.Name) else node.func.attr if isinstance(node.func, ast.Attribute) else None
                    if name in {"__import__", "import_module", "exec", "eval", "open", "read_text", "read_bytes"}:
                        _reject("dependency_dynamic_or_external")
                    if name == "read_resource" and (len(node.args) != 1 or not isinstance(node.args[0], ast.Constant)
                            or not isinstance(node.args[0].value, str) or node.args[0].value not in files):
                        _reject("dependency_resource_missing")
                references = []
                if isinstance(node, ast.Import):
                    references = [item.name for item in node.names]
                if isinstance(node, ast.ImportFrom):
                    if node.level:
                        current = module if path.endswith("/__init__.py") or path == "__init__.py" else module.rsplit(".", 1)[0]
                        parts = current.split(".")
                        if node.level > len(parts):
                            _reject("dependency_unresolved")
                        base = ".".join(parts[:len(parts) - node.level + 1])
                        if node.module:
                            references = [base + "." + node.module]
                        else:
                            references = [base + "." + item.name for item in node.names]
                    else:
                        references = [node.module or ""]
                for reference in references:
                    if reference in modules or reference in packages:
                        continue
                    if reference.split(".")[0] not in sys.stdlib_module_names:
                        _reject("dependency_unresolved")
                    requirements.add(reference.split(".")[0])
        return ([self.runtime("python_stdlib", {"kind": "python_stdlib", "modules": sorted(requirements),
            "required_runtime": "android_signed_isolated_python", "source_files_included": False})] if requirements else [])

    def protocol(self, key):
        if key in self.active:
            _reject("dependency_cycle")
        protocol = self.store.protocols.get(key)
        if protocol is None or (protocol.protocol_id, protocol.version,
                sequence_canonical_hash(protocol.model_dump(mode="json"))) != key:
            _reject("protocol_exact_version_unavailable")
        identifier = "protocol_" + hashlib.sha256(_json([key[0], key[2]])).hexdigest()[:32]
        if identifier in self.members:
            return identifier
        self.active.add(key)
        try:
            files = {"definition.json": _json(protocol.model_dump(mode="json"))}
            package_hash = self.store.package_hashes.get(key)
            activation = getattr(self.provider, "activation_owner", None) if package_hash is not None else None
            migration = getattr(activation, "reference_migration", None)
            revision = migration.by_target.get(key) if migration is not None else None
            if revision is not None:
                _, source, package, _ = self.provider._candidate(revision.frozen.candidate_id)
                if (source != revision.source or package.package_hash != revision.frozen.package_hash
                        or package_hash != revision.package_hash):
                    _reject("published_material_changed")
                files.update({"candidate/" + item.path: item.content.encode("utf-8") for item in package.files})
                files["builtin_reference_revision.json"] = _json({"certificate": revision.certificate,
                    "revision_package_hash": revision.package_hash, "approval_transferred": False})
            elif package_hash is not None:
                with self.provider._database() as db:
                    rows = db.execute("SELECT candidate_id FROM sequence_authoring_publications WHERE protocol_id=? AND version=? AND package_hash=?",
                        (key[0], key[1], package_hash)).fetchall()
                if len(rows) != 1:
                    _reject("published_material_unavailable")
                _, actual, package, _ = self.provider._candidate(rows[0][0])
                if actual != protocol or package.package_hash != package_hash:
                    _reject("published_material_changed")
                files.update({"candidate/" + item.path: item.content.encode("utf-8") for item in package.files})
                files["publication_source.json"] = _json({"candidate_id": rows[0][0], "package_hash": package_hash,
                    "definition_hash": key[2], "approval_transferred": False})
            elif key not in self.store.bundled_protocols:
                _reject("protocol_material_unavailable")
            dependencies = []
            for node in protocol.nodes:
                if node.node_type == ProtocolNodeType.PROTOCOL:
                    spec = self.store.extra_specs.get((key, node.node_id))
                    if not isinstance(spec, dict):
                        _reject("dependency_unresolved")
                    dependencies.append(self.protocol((spec["protocol_id"], spec["version"], spec["definition_hash"])))
                elif node.node_type in {ProtocolNodeType.SKILL, ProtocolNodeType.MCP}:
                    bindings = self.store.bindings.skills if node.node_type == ProtocolNodeType.SKILL else self.store.bindings.mcps
                    choices = [item for item in bindings if item.spec.pin.protocol_id == key[0]
                        and item.spec.pin.protocol_version == key[1] and item.spec.pin.definition_hash == key[2]
                        and item.spec.pin.node_id == node.node_id]
                    if len(choices) != 1:
                        _reject("dependency_unresolved")
                    dependencies.append(self.interface(node.interface_ref.ref_id, binding=choices[0]))
                elif node.node_type == ProtocolNodeType.SCRIPT:
                    choices = [item for item in self.store.bindings.scripts if item.pin.protocol_id == key[0]
                        and item.pin.protocol_version == key[1] and item.pin.definition_hash == key[2]
                        and item.pin.node_id == node.node_id]
                    if len(choices) != 1:
                        _reject("dependency_unresolved")
                    binding = choices[0]
                    material = getattr(binding, "files", None)
                    if material is not None:
                        source_files = {item.path: item.content.encode("utf-8") for item in material}
                    else:
                        path = binding.handler.source_path
                        if path.is_symlink():
                            _reject("script_source_changed")
                        with path.open("rb") as stream:
                            raw = stream.read(MAX_FILE_BYTES + 1)
                        if len(raw) > MAX_FILE_BYTES:
                            _reject("script_source_changed")
                        source_files = {"implementation.py": raw}
                    source = getattr(binding, "source_path", "implementation.py")
                    if source not in source_files or hashlib.sha256(source_files[source]).hexdigest() != binding.handler.source_sha256:
                        _reject("script_source_changed")
                    requirements = self.python_requirements(source_files)
                    descriptor = {"source_path": source, "entrypoint": binding.handler.entrypoint,
                        "source_sha256": binding.handler.source_sha256, "profile": binding.handler.profile}
                    script_version = sequence_canonical_hash({"descriptor": descriptor,
                        "files": {path: hashlib.sha256(raw).hexdigest() for path, raw in source_files.items()}})
                    dependencies.append(self.member("script", node.interface_ref.ref_id, script_version,
                        {"definition.json": _json(descriptor),
                         **{"source/" + path: raw for path, raw in source_files.items()}}, requirements))
                elif node.node_type in {ProtocolNodeType.TOOL, ProtocolNodeType.MEMORY}:
                    if node.interface_ref is None:
                        _reject("dependency_unresolved")
                    dependencies.append(self.tool(node.interface_ref.ref_id))
                elif node.node_type in {ProtocolNodeType.LLM_STEP, ProtocolNodeType.FRONTEND, ProtocolNodeType.POLICY}:
                    dependencies.append(self.runtime("sequence_" + node.node_type.value,
                        {"kind": node.node_type.value, "node": node.model_dump(mode="json"),
                            "execution_requires_original_owner": True, "approval_transferred": False}))
                elif node.node_type not in {ProtocolNodeType.CONDITION, ProtocolNodeType.OUTPUT}:
                    _reject("dependency_unresolved")
            return self.member("protocol", key[0], key[2], files, dependencies)
        finally:
            self.active.remove(key)

    def interface(self, reference, *, binding=None):
        key = ("interface", reference)
        if key in self.active:
            _reject("dependency_cycle")
        self.active.add(key)
        try:
            return self._interface(reference, binding=binding)
        finally:
            self.active.remove(key)

    def _interface(self, reference, *, binding=None):
        from mobile_sequence_nodes import TrustedSkillBinding, TrustedMcpBinding
        if binding is None:
            bindings = (*self.store.bindings.skills, *self.store.bindings.mcps)
            choices = [item for item in bindings if item.spec.pin.interface_ref_id == reference]
            if not choices or any(item.spec.card_json != choices[0].spec.card_json for item in choices):
                _reject("owner_exact_version_unavailable")
            binding = choices[0]
        card = binding.spec.card()
        config = {"card": card.model_dump(mode="json"), "argument_bindings": json.loads(binding.spec.argument_bindings_json),
            "permission_scope": binding.spec.permission_scope, "timeout_seconds": binding.spec.timeout_seconds,
            "max_result_bytes": binding.spec.max_result_bytes, "permissions_transferred": False}
        dependencies = []
        if type(binding) is TrustedSkillBinding:
            raw = binding.definition.instructions.encode("utf-8")
            if hashlib.sha256(raw).hexdigest() != binding.definition.source_sha256:
                _reject("skill_source_changed")
            route = getattr(binding.service, "route", None)
            if route is not None:
                config["route"] = {key: route[key] for key in ("descriptor_refs", "output_schema", "result_format", "timeout_seconds")}
                dependencies.extend(self.tool(reference) for reference in route["descriptor_refs"])
                dependencies.append(self.runtime("beichen_skill_owner", {"kind": "managed_skill", "requires_current_run": True,
                    "model_and_channel_configuration_included": False}))
            else:
                from mobile_sequence_skills import PrepareSearchQuerySkillOwner
                if type(binding.service) is not PrepareSearchQuerySkillOwner:
                    _reject("skill_owner_material_unavailable")
                dependencies.append(self.runtime("android_prepare_search_query", {"kind": "release_skill_owner",
                    "source_sha256": binding.definition.source_sha256, "requires_signed_app_owner": True}))
            return self.member("skill", reference, binding.definition.definition_hash,
                {"definition.json": _json(config), "SKILL.md": raw}, dependencies)
        if type(binding) is not TrustedMcpBinding:
            _reject("owner_material_unavailable")
        connection = getattr(binding.service, "connection", None)
        if connection is None:
            _reject("mcp_public_configuration_unavailable")
        from mobile_sequence_managed_nodes import _endpoint
        _endpoint(connection.endpoint)
        config.update(server_id=binding.server_id, tool_name=binding.tool_name,
            endpoint=connection.endpoint, tool_names=[list(item) for item in connection.tool_names],
            output_keys=list(binding.output_keys), credentials_included=False, remote_server_code_included=False)
        dependencies.append(self.runtime("official_remote_mcp_sdk", {"kind": "mcp_endpoint",
            "endpoint": connection.endpoint, "server_ref": connection.entry.server_ref,
            "configuration_sha256": connection.entry.configuration_sha256,
            "tool_name": binding.tool_name, "remote_server_code_included": False,
            "sdk_and_explicit_current_authorization_required": True, "credentials_included": False}))
        return self.member("mcp", reference, sequence_canonical_hash(config), {"definition.json": _json(config)}, dependencies)

    def tool(self, reference):
        key = ("tool", reference)
        if key in self.active:
            _reject("dependency_cycle")
        self.active.add(key)
        try:
            return self._tool(reference)
        finally:
            self.active.remove(key)

    def _tool(self, reference):
        choices = [item for item in self.catalog.capabilities if item.capability_id == reference or item.llm_name == reference]
        if len(choices) != 1:
            _reject("tool_dependency_unavailable")
        definition = choices[0]
        version = sequence_canonical_hash(definition.model_dump(mode="json"))
        registration = self.app.capability_registry.resolve(self.catalog, definition.llm_name)
        files = {"definition.json": _json(definition.model_dump(mode="json"))}
        dependencies = []
        from mobile_beichen_tool_authoring import _FrozenToolHandler
        if type(registration.handler) is _FrozenToolHandler:
            handler = registration.handler
            candidate = handler.check(definition)
            files["candidate.json"] = _json(candidate.model_dump(mode="json", exclude={"files"}))
            source_files = {item.path: item.content.encode("utf-8") for item in candidate.files}
            files.update({"source/" + path: raw for path, raw in source_files.items()})
            dependencies.extend(self.python_requirements(source_files))
            for item in candidate.tools:
                if item.binding.kind == "trusted_owner":
                    managed = self.provider.managed_nodes
                    if managed is None:
                        _reject("owner_material_unavailable")
                    resolved = managed.resolve_tool_binding(item.binding.owner_ref)
                    pin = handler.pins.get(item.definition.capability_id)
                    if not isinstance(pin, dict) or resolved is None or resolved.owner_version != pin.get("owner_version"):
                        _reject("owner_exact_version_unavailable")
                    binding = managed._binding_history.get(item.binding.owner_ref)
                    if binding is None:
                        _reject("owner_exact_version_unavailable")
                    dependencies.append(self.interface(item.binding.owner_ref, binding=binding))
            version = sequence_canonical_hash({"definition": definition.model_dump(mode="json"),
                "candidate": candidate.model_dump(mode="json"), "owner_pins": handler.pins})
        else:
            dependencies.append(self.runtime("capability_" + definition.capability_id, {"kind": "installed_capability",
                "capability_id": definition.capability_id, "definition_hash": version,
                "implementation_requires_original_installed_owner": True, "implementation_source_included": False}))
        return self.member("tool", definition.capability_id, version, files, dependencies)
