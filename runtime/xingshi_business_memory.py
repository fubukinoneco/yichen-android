"""Privileged original seven-zone maintenance with verified initial ancestry.

The initial M01 verifier is deliberately unchanged. Maintained records must
add a checked revision/input chain and a trusted reauthentication receipt;
changing revision alone never turns an initial closure into a valid edit.
"""
from __future__ import annotations

import copy
import json
from contextlib import contextmanager, nullcontext

from xingshi_business_contracts import identifier
from xingshi_contracts import (
    MAX_TEXT_BYTES, XingshiAccessDenied, XingshiIntegrityError,
    XingshiInvalidRequest, XingshiSourceConflict, canonical_bytes,
    canonical_hash, checked_hash, checked_int, checked_text, hash_without_field,
)
from xingshi_projection import model_visible, public_timestamp, validate_canonical_memory_id
from xingshi_sqlite import XingshiMemoryStore

PURPOSE = "memory_privileged_maintain"
_REQUEST = {"workspace_id", "canonical_memory_id", "expected_revision", "action", "zones", "reason", "actor_person_id", "now_unix_ms"}
_REAUTH = {"receipt_id", "actor_person_id", "proposal_id", "candidate_sha256", "purpose", "decision", "credential_revision", "issued_at_unix_ms", "expires_at_unix_ms"}
_MUTABLE = {"content", "zone_schema_version", "path_json", "memory_type", "source_identity_json", "body_parts_json", "relations_json", "memory_status", "status_report_json", "revision", "updated_at_unix_ms", "ingress_domain", "stable_endpoint", "activity_scope", "is_model_visible"}
_DDL = """CREATE TABLE IF NOT EXISTS xingshi_memory_maintenance_proofs (
    workspace_id TEXT NOT NULL, canonical_memory_id TEXT NOT NULL, revision INTEGER NOT NULL,
    proof_json TEXT NOT NULL CHECK(json_valid(proof_json)),
    PRIMARY KEY(workspace_id,canonical_memory_id,revision))"""
_FENCE_DDL = """CREATE TABLE IF NOT EXISTS reading_increment_fences (
    workspace_id TEXT NOT NULL, fence_id TEXT NOT NULL, holder_id TEXT NOT NULL,
    acquired_at_unix_ms INTEGER NOT NULL CHECK(acquired_at_unix_ms>0),
    expires_at_unix_ms INTEGER NOT NULL CHECK(expires_at_unix_ms>acquired_at_unix_ms),
    released_at_unix_ms INTEGER CHECK(released_at_unix_ms IS NULL OR released_at_unix_ms>=acquired_at_unix_ms),
    PRIMARY KEY(workspace_id,fence_id))"""


def validate_zones(zones, canonical_port, *, allow_segmented=False):
    fields = {"zone_schema_version", "canonical_memory_id", "path", "memory_type", "source_identity", "body_parts", "relations", "memory_status"}
    if not isinstance(zones, dict) or set(zones) != fields or type(zones["zone_schema_version"]) is not int or zones["zone_schema_version"] != 1:
        raise XingshiInvalidRequest()
    validate_canonical_memory_id(zones["canonical_memory_id"])
    path, source, status = zones["path"], zones["source_identity"], zones["memory_status"]
    if not isinstance(path, dict) or set(path) != {"ingress_domain", "stable_endpoint", "activity_scope"}:
        raise XingshiInvalidRequest()
    for text in [*path.values(), zones["memory_type"]]:
        checked_text(text, max_bytes=1024)
    parts = zones["memory_type"].split(".")
    if len(parts) != 2 or not all(parts):
        raise XingshiInvalidRequest()
    if not isinstance(source, dict) or set(source) != {"actor", "source", "identity_snapshot"} or not isinstance(source["actor"], dict) or not isinstance(source["source"], dict):
        raise XingshiInvalidRequest()
    for key in ("body_parts", "relations"):
        if not isinstance(zones[key], list) or any(not isinstance(part, dict) for part in zones[key]):
            raise XingshiInvalidRequest()
    if not zones["body_parts"] or not isinstance(status, dict) or set(status) != {"state", "objective_report"} or status["state"] not in {"complete", "partial", "conflict", "damaged"}:
        raise XingshiInvalidRequest()
    report = status["objective_report"]
    from mobile_memory_segments import MAX_LOGICAL_FIELD_BYTES
    if (status["state"] == "complete" and report is not None) or (status["state"] != "complete" and not isinstance(report, dict)) or len(canonical_bytes(zones, canonical_port)) > (MAX_LOGICAL_FIELD_BYTES if allow_segmented else MAX_TEXT_BYTES):
        raise XingshiInvalidRequest()
    return copy.deepcopy(zones)


def _zones(row):
    return {"zone_schema_version": row["zone_schema_version"], "canonical_memory_id": row["canonical_memory_id"],
            "path": json.loads(row["path_json"]), "memory_type": row["memory_type"],
            "source_identity": json.loads(row["source_identity_json"]), "body_parts": json.loads(row["body_parts_json"]),
            "relations": json.loads(row["relations_json"]), "memory_status": {"state": row["memory_status"], "objective_report": json.loads(row["status_report_json"]) if row["status_report_json"] else None}}


class _OneRow:
    def __init__(self, row):
        self.row = row

    def fetchone(self):
        return self.row


class _InitialAncestryView:
    """Read-only view: original verifier sees only its immutable initial row."""
    def __init__(self, connection, workspace, memory_id, baseline):
        self.connection, self.key, self.baseline = connection, (workspace, memory_id), baseline

    def execute(self, sql, parameters=()):
        if sql == "SELECT * FROM formal_memory_records WHERE workspace_id=? AND canonical_memory_id=?" and tuple(parameters) == self.key:
            return _OneRow(self.baseline)
        if not sql.startswith("SELECT "):
            raise XingshiIntegrityError("xingshi.formal.initial_ancestry_not_read_only")
        return self.connection.execute(sql, parameters)


class MaintainedXingshiMemoryStore(XingshiMemoryStore):
    def __init__(self, database, *, access_port=None, canonical_port=None, maintenance_reauth_port=None):
        super().__init__(database, access_port=access_port, canonical_port=canonical_port)
        self._reauth = maintenance_reauth_port
        database.initialize_schema("xingshi.formal.maintenance", 1, (_DDL, _FENCE_DDL))

    def _storage_proof(self, db, workspace, memory_id, revision, stored):
        from mobile_memory_segments import restore_field
        return restore_field(db, self._canonical, workspace=workspace, object_id=memory_id,
            version="input:" + str(revision), field="maintenance_proof_json", text=stored)

    def _store_proof(self, db, workspace, memory_id, revision, proof):
        from mobile_memory_segments import store_field
        return store_field(db, self._canonical, workspace=workspace, object_id=memory_id,
            version="input:" + str(revision), field="maintenance_proof_json", text=self._json(proof), representation="object")

    @contextmanager
    def _maintenance_transaction(self, scope, action, *, write):
        guard = getattr(self._access, "authenticated_operation", None)
        with guard() if guard is not None else nullcontext():
            self._authorize(scope, action)
            with self.database.transaction(write=write) as db:
                self._binding(db, scope)
                yield db
                self._authorize(scope, action)
                self._binding(db, scope)

    def _request(self, request):
        if not isinstance(request, dict) or set(request) != _REQUEST:
            raise XingshiInvalidRequest()
        for key in ("workspace_id", "actor_person_id"):
            identifier(request[key])
        validate_canonical_memory_id(request["canonical_memory_id"])
        checked_int(request["expected_revision"], minimum=1)
        checked_int(request["now_unix_ms"], minimum=1)
        checked_text(request["reason"], max_bytes=4096)
        if request["action"] == "update":
            zones = validate_zones(request["zones"], self._canonical)
            if zones["canonical_memory_id"] != request["canonical_memory_id"]:
                raise XingshiInvalidRequest()
        elif request["action"] != "tombstone" or request["zones"] is not None:
            raise XingshiInvalidRequest()
        return copy.deepcopy(request)

    def maintenance_candidate_sha256(self, request):
        request = self._request(request)
        return canonical_hash({"schema_version": 1, **{key: request[key] for key in _REQUEST - {"now_unix_ms"}}}, self._canonical)

    def _validate_reauth(self, request, reauth, candidate):
        if not isinstance(reauth, dict) or set(reauth) != _REAUTH:
            raise XingshiAccessDenied()
        for key in ("receipt_id", "actor_person_id", "proposal_id"):
            identifier(reauth[key])
        checked_hash(reauth["candidate_sha256"])
        for key in ("credential_revision", "issued_at_unix_ms", "expires_at_unix_ms"):
            checked_int(reauth[key], minimum=1)
        if (reauth["actor_person_id"] != request["actor_person_id"] or reauth["candidate_sha256"] != candidate
                or reauth["proposal_id"] != "memmaint:" + candidate[:32] or reauth["purpose"] != PURPOSE or reauth["decision"] != "yes"
                or not reauth["issued_at_unix_ms"] <= request["now_unix_ms"] <= reauth["expires_at_unix_ms"]
                or reauth["expires_at_unix_ms"] <= reauth["issued_at_unix_ms"]):
            raise XingshiAccessDenied()

    @staticmethod
    def _target(row, zones):
        return {"workspace_id": row["workspace_id"], "canonical_memory_id": row["canonical_memory_id"], "revision": row["revision"], "zones": zones,
                "created_at_unix_ms": row["created_at_unix_ms"], "updated_at_unix_ms": row["updated_at_unix_ms"]}

    def formal_memory_maintenance_target(self, scope, memory_id):
        validate_canonical_memory_id(memory_id)
        with self._maintenance_transaction(scope, "formal_memory.maintenance_target", write=False) as db:
            self._read_verified(db, scope.workspace_id, memory_id)
            row = db.execute("SELECT * FROM formal_memory_records WHERE workspace_id=? AND canonical_memory_id=?", (scope.workspace_id, memory_id)).fetchone()
            row = self._storage_row(db, row)
            return self._target(row, validate_zones(_zones(row), self._canonical, allow_segmented=True))

    def maintain_formal_memory(self, scope, request, reauth):
        request = self._request(request)
        candidate = self.maintenance_candidate_sha256(request)
        self._validate_reauth(request, reauth, candidate)
        if request["workspace_id"] != scope.workspace_id or self._reauth is None:
            raise XingshiAccessDenied()
        # Scope owns the installation; the verified actor is its social PID,
        # not the installation UUID. The native port proves this binding.
        # This port verifies an already issued native governance receipt. It
        # must not prompt for a password or accept caller metadata as authority.
        self._reauth.verify(scope, request=copy.deepcopy(request), receipt=copy.deepcopy(reauth), candidate_sha256=candidate)
        with self._maintenance_transaction(scope, PURPOSE, write=True) as db:
            now, memory_id = request["now_unix_ms"], request["canonical_memory_id"]
            self._read_verified(db, scope.workspace_id, memory_id)
            row = db.execute("SELECT * FROM formal_memory_records WHERE workspace_id=? AND canonical_memory_id=?", (scope.workspace_id, memory_id)).fetchone()
            raw_row, row = row, self._storage_row(db, row)
            if row["revision"] != request["expected_revision"]:
                raise XingshiSourceConflict("xingshi.formal_memory_maintenance_conflict")
            if db.execute("SELECT 1 FROM reading_increment_fences WHERE workspace_id=? AND released_at_unix_ms IS NULL AND expires_at_unix_ms>? LIMIT 1", (scope.workspace_id, now)).fetchone():
                raise XingshiSourceConflict("xingshi.formal_memory_maintenance_conflict")
            zones = request["zones"]
            if request["action"] == "tombstone":
                zones = _zones(row)
                zones.update(body_parts=[{"kind": "human_maintenance_tombstone", "message": "This memory was logically deleted by a human core administrator.", "reason": request["reason"], "replaced_revision": request["expected_revision"]}], relations=[],
                             memory_status={"state": "damaged", "objective_report": {"kind": "human_error_replacement", "reason": request["reason"], "replaced_revision": request["expected_revision"]}})
            zones = validate_zones(zones, self._canonical)
            revision = checked_int(max(now, row["updated_at_unix_ms"] + 1, row["revision"] + 1), minimum=1)
            input_row = db.execute("SELECT organizer_input_json FROM formal_memory_organizer_inputs WHERE workspace_id=? AND canonical_memory_id=? AND input_revision=?", (scope.workspace_id, memory_id, row["revision"])).fetchone()
            organizer = {**json.loads(self._storage_input(db, scope.workspace_id, memory_id, row["revision"], input_row[0])), "final_standard_information": json.loads(row["final_standard_information_json"])}
            organizer.update(input_revision=revision, zones=zones)
            organizer["input_sha256"] = hash_without_field(organizer, "input_sha256", self._canonical)
            _, head = self._verified_heads(db, scope.workspace_id)
            sequence, origin_kind = checked_int(head + 1, minimum=1), "human_revision" if request["action"] == "update" else "error_replacement"
            stored = {key: value for key, value in organizer.items() if key != "final_standard_information"}
            db.execute("INSERT INTO formal_memory_organizer_inputs (workspace_id,canonical_memory_id,input_revision,organizer_input_seq,origin_kind,origin_m01_seq,memory_revision,organizer_input_json,organizer_input_sha256,created_at_unix_ms) VALUES (?,?,?,?,?,?,?,?,?,?)", (scope.workspace_id, memory_id, revision, sequence, origin_kind, None, revision, self._store_input(db, scope.workspace_id, memory_id, revision, stored), organizer["input_sha256"], revision))
            metadata = {"action": request["action"], "actor_person_id": request["actor_person_id"], "reason": request["reason"], "reauth_receipt_id": reauth["receipt_id"], "reauth_purpose": reauth["purpose"], "credential_revision": reauth["credential_revision"], "candidate_sha256": candidate}
            revision_dto = {"revision_schema_version": 1, "canonical_memory_id": memory_id, "revision": revision, "organizer_input_revision": revision, "organizer_input_sha256": organizer["input_sha256"], "zones_sha256": canonical_hash(zones, self._canonical), "created_at_unix_ms": revision, "maintenance": metadata}
            db.execute("INSERT INTO formal_memory_revisions VALUES (?,?,?,?,?,?,?,?)", (scope.workspace_id, memory_id, revision, self._json(revision_dto), revision, organizer["input_sha256"], revision_dto["zones_sha256"], revision))
            report = zones["memory_status"]["objective_report"]
            from mobile_memory_segments import store_memory_row
            mutable = store_memory_row(db, self._canonical, {"workspace_id": scope.workspace_id,
                "canonical_memory_id": memory_id, "origin_m01_seq": row["origin_m01_seq"], "revision": revision,
                "content": canonical_bytes(zones, self._canonical).decode("utf-8"), "path_json": self._json(zones["path"]),
                "source_identity_json": self._json(zones["source_identity"]), "body_parts_json": self._json(zones["body_parts"]),
                "relations_json": self._json(zones["relations"]), "status_report_json": self._json(report) if report is not None else None})
            changed = db.execute("UPDATE formal_memory_records SET content=?,zone_schema_version=?,path_json=?,memory_type=?,source_identity_json=?,body_parts_json=?,relations_json=?,memory_status=?,status_report_json=?,revision=?,updated_at_unix_ms=?,ingress_domain=?,stable_endpoint=?,activity_scope=?,is_model_visible=? WHERE workspace_id=? AND canonical_memory_id=? AND revision=?",
                (mutable["content"], zones["zone_schema_version"], mutable["path_json"], zones["memory_type"], mutable["source_identity_json"], mutable["body_parts_json"], mutable["relations_json"], zones["memory_status"]["state"], mutable["status_report_json"], revision, revision, *[zones["path"][key] for key in ("ingress_domain", "stable_endpoint", "activity_scope")], int(model_visible(zones)), scope.workspace_id, memory_id, row["revision"])).rowcount
            if changed != 1:
                raise XingshiSourceConflict()
            db.execute("UPDATE formal_memory_organizer_commit_heads SET highest_contiguous_organizer_input_seq=?,updated_at_unix_ms=? WHERE workspace_id=?", (sequence, now, scope.workspace_id))
            receipt = {"receipt_schema_version": 1, "workspace_id": scope.workspace_id, "canonical_memory_id": memory_id, "action": request["action"], "prior_revision": row["revision"], "revision": revision, "organizer_input_revision": revision, "organizer_input_seq": sequence, "origin_kind": origin_kind, "actor_person_id": request["actor_person_id"], "reauth_receipt_id": reauth["receipt_id"], "candidate_sha256": candidate, "maintained_at_unix_ms": revision}
            new_row = db.execute("SELECT * FROM formal_memory_records WHERE workspace_id=? AND canonical_memory_id=?", (scope.workspace_id, memory_id)).fetchone()
            result = {"target": self._target(new_row, zones), "receipt": receipt}
            first = db.execute("SELECT revision,proof_json FROM xingshi_memory_maintenance_proofs WHERE workspace_id=? AND canonical_memory_id=? ORDER BY revision LIMIT 1", (scope.workspace_id, memory_id)).fetchone()
            baseline = json.loads(self._storage_proof(db, scope.workspace_id, memory_id, first[0], first[1]))["baseline_record"] if first else dict(raw_row)
            proof = {"baseline_record": baseline, "request": request, "reauth": copy.deepcopy(reauth), "result": result}
            db.execute("INSERT INTO xingshi_memory_maintenance_proofs VALUES (?,?,?,?)", (scope.workspace_id, memory_id, revision, self._store_proof(db, scope.workspace_id, memory_id, revision, proof)))
            self._read_verified(db, scope.workspace_id, memory_id)
            return result

    def _read_verified(self, db, workspace, memory_id, *, verified_heads=None):
        current = db.execute("SELECT * FROM formal_memory_records WHERE workspace_id=? AND canonical_memory_id=?", (workspace, memory_id)).fetchone()
        if current is None or current["revision"] == current["created_at_unix_ms"]:
            return super()._read_verified(db, workspace, memory_id, verified_heads=verified_heads)
        rows = db.execute("SELECT revision,proof_json FROM xingshi_memory_maintenance_proofs WHERE workspace_id=? AND canonical_memory_id=? ORDER BY revision", (workspace, memory_id)).fetchall()
        if not rows:
            raise XingshiIntegrityError("xingshi.formal.maintenance_proof_missing")
        try:
            baseline = json.loads(self._storage_proof(db, workspace, memory_id, rows[0]["revision"], rows[0]["proof_json"]))["baseline_record"]
            initial = super()._read_verified(_InitialAncestryView(db, workspace, memory_id, baseline), workspace, memory_id,
                verified_heads=verified_heads)
            if set(baseline) != set(current.keys()) or any(current[key] != baseline[key] for key in set(baseline) - _MUTABLE):
                raise XingshiIntegrityError("xingshi.formal.maintenance_origin_changed")
            previous = baseline["revision"]
            base_input_row = db.execute("SELECT organizer_input_json FROM formal_memory_organizer_inputs WHERE workspace_id=? AND canonical_memory_id=? AND input_revision=?", (workspace, memory_id, previous)).fetchone()
            base_input = json.loads(self._storage_input(db, workspace, memory_id, previous, base_input_row[0]))
            previous_sequence = db.execute("SELECT organizer_input_seq FROM formal_memory_organizer_inputs WHERE workspace_id=? AND canonical_memory_id=? AND input_revision=?", (workspace, memory_id, previous)).fetchone()[0]
            logical_baseline = self._storage_row(db, baseline)
            expected_zones = _zones(logical_baseline)
            for proof_row in rows:
                proof = json.loads(self._storage_proof(db, workspace, memory_id, proof_row["revision"], proof_row["proof_json"]))
                if set(proof) != {"baseline_record", "request", "reauth", "result"} or proof["baseline_record"] != baseline:
                    raise XingshiIntegrityError()
                request, reauth, result = self._request(proof["request"]), proof["reauth"], proof["result"]
                candidate = self.maintenance_candidate_sha256(request)
                self._validate_reauth(request, reauth, candidate)
                revision = proof_row["revision"]
                if request["workspace_id"] != workspace or request["canonical_memory_id"] != memory_id or request["expected_revision"] != previous or revision != max(request["now_unix_ms"], previous + 1):
                    raise XingshiIntegrityError()
                if request["action"] == "update":
                    expected_zones = request["zones"]
                else:
                    expected_zones = copy.deepcopy(expected_zones)
                    expected_zones.update(body_parts=[{"kind": "human_maintenance_tombstone", "message": "This memory was logically deleted by a human core administrator.", "reason": request["reason"], "replaced_revision": previous}], relations=[], memory_status={"state": "damaged", "objective_report": {"kind": "human_error_replacement", "reason": request["reason"], "replaced_revision": previous}})
                validate_zones(expected_zones, self._canonical)
                input_row = db.execute("SELECT * FROM formal_memory_organizer_inputs WHERE workspace_id=? AND canonical_memory_id=? AND input_revision=?", (workspace, memory_id, revision)).fetchone()
                rev_row = db.execute("SELECT * FROM formal_memory_revisions WHERE workspace_id=? AND canonical_memory_id=? AND revision=?", (workspace, memory_id, revision)).fetchone()
                if input_row is None or rev_row is None:
                    raise XingshiIntegrityError()
                expected_input = {**base_input, "input_revision": revision, "zones": expected_zones, "final_standard_information": json.loads(logical_baseline["final_standard_information_json"])}
                expected_input["input_sha256"] = hash_without_field(expected_input, "input_sha256", self._canonical)
                stored_input = {key: value for key, value in expected_input.items() if key != "final_standard_information"}
                origin_kind = "human_revision" if request["action"] == "update" else "error_replacement"
                expected_revision = {"revision_schema_version": 1, "canonical_memory_id": memory_id, "revision": revision, "organizer_input_revision": revision, "organizer_input_sha256": expected_input["input_sha256"], "zones_sha256": canonical_hash(expected_zones, self._canonical), "created_at_unix_ms": revision,
                    "maintenance": {"action": request["action"], "actor_person_id": request["actor_person_id"], "reason": request["reason"], "reauth_receipt_id": reauth["receipt_id"], "reauth_purpose": PURPOSE, "credential_revision": reauth["credential_revision"], "candidate_sha256": candidate}}
                expected_receipt = {"receipt_schema_version": 1, "workspace_id": workspace, "canonical_memory_id": memory_id, "action": request["action"], "prior_revision": previous, "revision": revision, "organizer_input_revision": revision, "organizer_input_seq": input_row["organizer_input_seq"], "origin_kind": origin_kind, "actor_person_id": request["actor_person_id"], "reauth_receipt_id": reauth["receipt_id"], "candidate_sha256": candidate, "maintained_at_unix_ms": revision}
                expected_target = {"workspace_id": workspace, "canonical_memory_id": memory_id, "revision": revision, "zones": expected_zones, "created_at_unix_ms": baseline["created_at_unix_ms"], "updated_at_unix_ms": revision}
                if (input_row["organizer_input_seq"] <= previous_sequence or input_row["origin_kind"] != origin_kind or input_row["origin_m01_seq"] is not None or input_row["memory_revision"] != revision or input_row["created_at_unix_ms"] != revision
                        or input_row["organizer_input_sha256"] != expected_input["input_sha256"] or json.loads(self._storage_input(db, workspace, memory_id, revision, input_row["organizer_input_json"])) != stored_input
                        or json.loads(rev_row["revision_json"]) != expected_revision or rev_row["organizer_input_revision"] != revision or rev_row["organizer_input_sha256"] != expected_input["input_sha256"] or rev_row["zones_sha256"] != expected_revision["zones_sha256"] or rev_row["created_at_unix_ms"] != revision
                        or result != {"target": expected_target, "receipt": expected_receipt}):
                    raise XingshiIntegrityError("xingshi.formal.maintenance_chain_changed")
                previous, previous_sequence = revision, input_row["organizer_input_seq"]
            logical_current = self._storage_row(db, current)
            if (current["revision"] != previous or current["updated_at_unix_ms"] != previous or _zones(logical_current) != expected_zones or logical_current["content"] != canonical_bytes(expected_zones, self._canonical).decode("utf-8")
                    or any(current[key] != expected_zones["path"][key] for key in ("ingress_domain", "stable_endpoint", "activity_scope")) or current["is_model_visible"] != int(model_visible(expected_zones))):
                raise XingshiIntegrityError("xingshi.formal.maintenance_current_changed")
            return {**initial, **expected_zones, "revision": previous, "modified_at": public_timestamp(previous)}
        except (ValueError, TypeError, KeyError, XingshiInvalidRequest, XingshiAccessDenied) as exc:
            raise XingshiIntegrityError("xingshi.formal.maintenance_chain_invalid") from exc
