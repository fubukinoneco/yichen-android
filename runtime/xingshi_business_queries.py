"""Original formal query contracts over the same verified SQLite authority.

Semantic retrieval is an explicit storage port, not a hidden model or a fake
empty result. Its three independent searches run outside identity/DB guards;
source/execution/lease and current-set epoch are checked again before return.
"""
from __future__ import annotations

import copy
import hashlib
import json
import time
from contextlib import nullcontext

from pydantic import ValidationError

from core.beichen_hub.identity_channels import channel_identity_group_key
from core.beichen_hub.capabilities.yichen_gateway import _is_xingshi_modified_at
from core.beichen_hub.xingshi_graph.formal_analysis import XingshiCognitionPayload, XingshiRelatedCognitionSnapshot

from xingshi_business_contracts import BUSINESS_STEP, DATASETS, identifier, normalize_selection
from xingshi_contracts import (
    XingshiAccessDenied, XingshiIntegrityError, XingshiInvalidRequest,
    XingshiNotFound, XingshiSourceConflict, canonical_bytes, checked_hash, checked_int, checked_text,
)
from xingshi_projection import public_timestamp, timestamp_millis
from mobile_tool_result_budget import bounded_model_chunk

_CHANNELS = ("tag", "synonym", "near_synonym", "antonym_or_reverse")
_QUERY_FIELDS = {"schema_version", "formal_run_id", "formal_step_id", "source_manifest_sha256", "candidate_statement", "synonym_terms", "near_synonym_terms", "antonym_or_reverse_terms", "tags", "source_refs"}
_RESULT_BUDGET = 1048576
_FREEZE_PAGE_ROWS = 256
_FREEZE_PAGE_BYTES = 2 * 1024 * 1024
_SUBJECT_FIELDS = ("objective_identity_attributes", "channel_identities", "objective_relationships", "subjective_relationships", "subjective_affinity", "knowledge_and_experiences", "long_term_summary", "person_relationships", "occurred_week")


class FormalBusinessQueries:
    def _content_chunk(self, value, offset, budget):
        raw = canonical_bytes(value, self._canonical)
        if offset >= len(raw) or offset and raw[offset] & 0xC0 == 0x80:
            raise XingshiInvalidRequest("xingshi.formal.business.invalid_utf8_offset")
        end = min(len(raw), offset + budget)
        while end < len(raw) and raw[end] & 0xC0 == 0x80:
            end -= 1
        chunk = raw[offset:end]
        return {"byte_offset": offset, "chunk_text": chunk.decode("utf-8"),
                "chunk_bytes": len(chunk), "total_bytes": len(raw),
                "next_offset": end if end < len(raw) else None,
                "chunk_sha256": hashlib.sha256(chunk).hexdigest(),
                "record_sha256": hashlib.sha256(raw).hexdigest()}

    def get_cognition_chunk(self, scope, request):
        if not isinstance(request, dict) or set(request) - {"cognition_id", "modified_at", "byte_offset", "max_output_bytes"}:
            raise XingshiInvalidRequest()
        cognition_id = identifier(request.get("cognition_id"))
        modified_at = request.get("modified_at")
        if not _is_xingshi_modified_at(modified_at):
            raise XingshiInvalidRequest("xingshi.formal.business.invalid_content_time")
        requested_time = timestamp_millis(modified_at)
        offset = checked_int(request.get("byte_offset", 0), maximum=512 * 1024 * 1024)
        budget = checked_int(request.get("max_output_bytes", 16384), minimum=1024, maximum=32768)
        with self._transaction(scope, "read_cognition", write=False) as db:
            row = self._entity(db, scope, "cognitions", cognition_id)
            if row is None:
                raise XingshiNotFound()
            revision = checked_int(row["revision"], minimum=1)
            updated = checked_int(row["updated_at_unix_ms"], minimum=1)
            if requested_time != max(revision, updated):
                raise XingshiSourceConflict("xingshi.formal.business.modified_at_conflict")
        # Match RuntimeCognitionRecord, not the private storage row. Optional
        # serde fields are absent when null; chunking runs outside both locks.
        try:
            value = XingshiCognitionPayload.model_validate({key: row.get(key)
                for key in XingshiCognitionPayload.model_fields}, strict=True).model_dump(mode="json", exclude_none=True)
        except ValidationError as error:
            raise XingshiIntegrityError("xingshi.formal.cognition_record_invalid") from error
        value.update(created_at=public_timestamp(row["created_at_unix_ms"]), modified_at=modified_at)
        result = {"cognition_id": cognition_id, "modified_at": modified_at,
                  **self._content_chunk(value, offset, budget)}
        result = bounded_model_chunk(result)
        with self._transaction(scope, "read_cognition", write=False) as db:
            current = db.execute("SELECT revision FROM cognition_records WHERE workspace_id=? AND cognition_id=?",
                                 (scope.workspace_id, cognition_id)).fetchone()
            if current is None or current[0] != revision:
                raise XingshiSourceConflict("xingshi.formal.business.modified_at_conflict")
        return result

    def audit_cognition(self, scope, request):
        allowed = {"action", "cognition_id", "revision_id", "origin_run_id", "commit_id", "audit_reason",
                   "limit", "offset", "byte_offset", "max_output_bytes"}
        if not isinstance(request, dict) or set(request) - allowed or request.get("action") not in {"read", "query"}:
            raise XingshiInvalidRequest()
        reason = checked_text(request.get("audit_reason"), max_bytes=512)
        if not reason.strip():
            raise XingshiInvalidRequest()
        selectors = {key: request.get(key) for key in ("cognition_id", "revision_id", "origin_run_id", "commit_id")}
        for value in selectors.values():
            if value is not None:
                identifier(value)
        if request["action"] == "read":
            if (selectors["revision_id"] is None or any(selectors[key] is not None for key in ("cognition_id", "origin_run_id", "commit_id"))
                    or request.get("limit") is not None or request.get("offset") is not None):
                raise XingshiInvalidRequest()
            offset = checked_int(request.get("byte_offset", 0), maximum=512 * 1024 * 1024)
            budget = checked_int(request.get("max_output_bytes", 16384), minimum=1024, maximum=32768)
            with self._transaction(scope, "audit_cognition", write=False) as db:
                row = self._entity(db, scope, "cognition_revision_ledger", selectors["revision_id"])
                if row is None:
                    raise XingshiNotFound()
            fields = ("revision_id", "new_cognition_id", "new_cognition_payload", "all_old_refs", "model_judgment",
                      "model_reasoning", "operations", "origin_run_id", "origin_step_id", "origin_item_index", "commit_id", "created_at_unix_ms")
            result = {"dataset": "cognition_revision_ledger", "revision_id": selectors["revision_id"],
                      **self._content_chunk({key: row.get(key) for key in fields}, offset, budget)}
            result = bounded_model_chunk(result)
            with self._transaction(scope, "audit_cognition", write=False) as db:
                current = db.execute("SELECT revision FROM cognition_revision_ledger WHERE workspace_id=? AND revision_id=?",
                                     (scope.workspace_id, selectors["revision_id"])).fetchone()
                if current is None or current[0] != row["revision"]:
                    raise XingshiSourceConflict("xingshi.formal.business_revision_conflict")
            return result
        if not any(value is not None for value in selectors.values()) or "byte_offset" in request:
            raise XingshiInvalidRequest()
        limit = checked_int(request.get("limit", 20), minimum=1, maximum=50)
        offset = checked_int(request.get("offset", 0), maximum=10000)
        budget = checked_int(request.get("max_output_bytes", 24576), minimum=1024, maximum=40960)
        where, params = ["workspace_id=?"], [scope.workspace_id]
        if selectors["cognition_id"] is not None:
            where.append("(json_extract(record_json,'$.new_cognition_id')=? OR EXISTS(SELECT 1 FROM json_each(record_json,'$.all_old_refs') AS old_ref WHERE json_extract(old_ref.value,'$.cognition_id')=?))")
            params.extend([selectors["cognition_id"]] * 2)
        for key in ("revision_id", "origin_run_id", "commit_id"):
            if selectors[key] is not None:
                where.append(f"json_extract(record_json,'$.{key}')=?")
                params.append(selectors[key])
        sql = """SELECT revision_id,revision,json_extract(record_json,'$.workspace_id') AS owner_workspace,
                 json_extract(record_json,'$.revision_id') AS record_id,json_extract(record_json,'$.revision') AS record_revision,
                 json_extract(record_json,'$.new_cognition_id') AS new_cognition_id,
                 json_extract(record_json,'$.origin_run_id') AS origin_run_id,
                 json_extract(record_json,'$.origin_step_id') AS origin_step_id,
                 json_extract(record_json,'$.origin_item_index') AS origin_item_index,
                 json_extract(record_json,'$.commit_id') AS commit_id,
                 json_extract(record_json,'$.created_at_unix_ms') AS created_at_unix_ms,
                 substr(json_extract(record_json,'$.model_judgment'),1,128) AS model_judgment,
                 substr(json_extract(record_json,'$.model_reasoning'),1,512) AS model_reasoning_summary,
                 (SELECT json_group_array(kind) FROM (SELECT DISTINCT json_extract(operation.value,'$.kind') AS kind
                    FROM json_each(record_json,'$.operations') AS operation
                    WHERE json_type(operation.value,'$.kind') IS NOT NULL ORDER BY kind)) AS kinds
                 FROM cognition_revision_ledger WHERE """ + " AND ".join(where) + " ORDER BY created_at_unix_ms DESC,revision_id LIMIT ? OFFSET ?"
        args = (*params, limit + 1, offset)
        with self._transaction(scope, "audit_cognition", write=False) as db:
            rows = db.execute(sql, args).fetchall()
        records = []
        for row in rows[:limit]:
            if (row["owner_workspace"] != scope.workspace_id or row["record_id"] != row["revision_id"]
                    or row["record_revision"] != row["revision"]):
                raise XingshiIntegrityError("xingshi.formal.entity_index_mismatch")
            item = {key: row[key] for key in ("revision_id", "new_cognition_id", "origin_run_id", "origin_step_id",
                    "origin_item_index", "commit_id", "created_at_unix_ms", "model_judgment", "model_reasoning_summary")}
            item["operation_kinds"] = json.loads(row["kinds"])
            if len(canonical_bytes([*records, item], self._canonical)) > budget:
                break
            records.append(item)
        if not records and rows:
            raise XingshiInvalidRequest("xingshi.formal.business_page_exceeds_output_budget")
        truncated = len(records) < len(rows)
        next_offset = offset + len(records) if truncated else None
        if next_offset is not None and next_offset > 10000:
            raise XingshiInvalidRequest("xingshi.formal.business_page_requires_narrower_query")
        result = {"dataset": "cognition_revision_ledger", "records": records, "limit": limit, "offset": offset,
                  "next_offset": next_offset, "truncated": truncated, "output_bytes": len(canonical_bytes(records, self._canonical))}
        with self._transaction(scope, "audit_cognition", write=False) as db:
            current = db.execute(sql, args).fetchall()
            if [tuple(row) for row in current] != [tuple(row) for row in rows]:
                raise XingshiSourceConflict("xingshi.formal.business_revision_conflict")
        return result

    def _query_binding(self, db, scope, request, *, verify_source=True):
        run = self._run(db, scope, request["formal_run_id"])
        step = self._step(db, run["run_id"], request["formal_step_id"])
        if (run["task_kind"] != "daily_cognition_and_temporary_knowledge" or run["status"] != "running"
                or run["source_manifest_sha256"] != request["source_manifest_sha256"] or step is None
                or step["step_kind"] != BUSINESS_STEP[run["task_kind"]] or step["status"] != "running"
                or step["input_sha256"] != request["source_manifest_sha256"]):
            raise XingshiSourceConflict("xingshi.formal.task_bound_cognition_binding_mismatch")
        execution = self._execution(db, scope, formal_run_id=run["run_id"], step_id=step["step_id"], attempt=step["attempt"], expected_step=step)
        if execution["auth_generation"] != scope.auth_generation or execution["auth_session_id"] != scope.auth_session_id:
            raise XingshiAccessDenied()
        _, queue_row = self.jobs._load(db, scope, run["job_id"])
        self._fence(db, scope, run, {"job_id": run["job_id"], "worker_id": queue_row["lease_owner"], "step_id": step["step_id"], "step_kind": step["step_kind"], "attempt": step["attempt"]}, self.jobs._database_now(db))
        if verify_source:
            source = self._source(db, scope, run)
            if not set(request["source_refs"]) <= self._allowed_refs(source):
                raise XingshiIntegrityError("xingshi.formal.task_bound_cognition_source_mismatch")
        return run, step

    def _cognition_epoch(self, db, scope):
        row = db.execute("SELECT current_set_epoch FROM cognition_workspace_epochs WHERE workspace_id=?", (scope.workspace_id,)).fetchone()
        return row[0] if row else 0

    def _freeze_cognition_snapshot(self, scope, request, byte_budget, record_budget):
        duration = checked_int(getattr(self._semantic_search, "time_budget_ms", 15000), minimum=1, maximum=60000)
        deadline = time.monotonic() + duration / 1000

        def check_budget():
            if time.monotonic() >= deadline:
                raise XingshiSourceConflict("xingshi.formal.task_bound_cognition_snapshot_budget_exhausted")

        check_budget()
        with self._transaction(scope, "task_bound_cognition", write=False) as db:
            _, step = self._query_binding(db, scope, request)
            attempt = step["attempt"]
            epoch = self._cognition_epoch(db, scope)
        check_budget()
        rows, cursor, raw_bytes, canonical_size = [], "", 0, 0
        while True:
            check_budget()
            with self._transaction(scope, "task_bound_cognition", write=False) as db:
                _, step = self._query_binding(db, scope, request, verify_source=False)
                if step["attempt"] != attempt or self._cognition_epoch(db, scope) != epoch:
                    raise XingshiSourceConflict("xingshi.formal.task_bound_cognition_snapshot_stale")
                metadata = db.execute("SELECT cognition_id,length(CAST(record_json AS BLOB)) AS record_bytes FROM cognition_records WHERE workspace_id=? AND cognition_id>? ORDER BY cognition_id LIMIT ?", (scope.workspace_id, cursor, _FREEZE_PAGE_ROWS)).fetchall()
                selected, lengths, page_bytes = [], {}, 0
                for item in metadata:
                    length = checked_int(item["record_bytes"], minimum=1)
                    if length > _FREEZE_PAGE_BYTES:
                        raise XingshiInvalidRequest("xingshi.formal.task_bound_cognition_query_too_broad")
                    if page_bytes + length > _FREEZE_PAGE_BYTES:
                        break
                    selected.append(item["cognition_id"])
                    lengths[item["cognition_id"]] = length
                    page_bytes += length
                if len(rows) + len(selected) > record_budget or raw_bytes + page_bytes > byte_budget:
                    raise XingshiInvalidRequest("xingshi.formal.task_bound_cognition_query_too_broad")
                if selected:
                    placeholders = ",".join("?" for _ in selected)
                    page = db.execute("SELECT workspace_id,cognition_id,revision,record_json FROM cognition_records WHERE workspace_id=? AND cognition_id IN (" + placeholders + ") ORDER BY cognition_id", (scope.workspace_id, *selected)).fetchall()
                    if [item["cognition_id"] for item in page] != selected:
                        raise XingshiIntegrityError("xingshi.formal.entity_index_mismatch")
                else:
                    page = []
            check_budget()
            if not page:
                break
            # SQLite returns immutable raw rows from one page transaction.
            # Parse/canonical validation never retains the identity or DB lock.
            for item in page:
                check_budget()
                if len(item["record_json"].encode("utf-8")) != lengths[item["cognition_id"]]:
                    raise XingshiIntegrityError("xingshi.formal.entity_index_mismatch")
                try:
                    value = json.loads(item["record_json"])
                except (TypeError, ValueError) as exc:
                    raise XingshiIntegrityError("xingshi.formal.entity_index_mismatch") from exc
                if (not isinstance(value, dict) or item["workspace_id"] != scope.workspace_id
                        or value.get("workspace_id") != scope.workspace_id
                        or value.get("cognition_id") != item["cognition_id"]
                        or value.get("revision") != item["revision"]):
                    raise XingshiIntegrityError("xingshi.formal.entity_index_mismatch")
                canonical_size += len(canonical_bytes(value, self._canonical))
                if canonical_size > byte_budget:
                    raise XingshiInvalidRequest("xingshi.formal.task_bound_cognition_query_too_broad")
                rows.append(value)
            raw_bytes += page_bytes
            cursor = selected[-1]
        check_budget()
        with self._transaction(scope, "task_bound_cognition", write=False) as db:
            _, step = self._query_binding(db, scope, request)
            if step["attempt"] != attempt or self._cognition_epoch(db, scope) != epoch:
                raise XingshiSourceConflict("xingshi.formal.task_bound_cognition_snapshot_stale")
        check_budget()
        return rows, attempt, epoch

    def prepare_task_bound_cognition(self, scope, request, now_unix_ms):
        if not isinstance(request, dict) or set(request) != _QUERY_FIELDS or type(request["schema_version"]) is not int or request["schema_version"] != 1:
            raise XingshiInvalidRequest("xingshi.formal.task_bound_cognition_invalid_request")
        checked_int(now_unix_ms, minimum=1)
        identifier(request["formal_run_id"])
        if request["formal_step_id"] != "03-daily-cognition-and-temporary-knowledge":
            raise XingshiInvalidRequest("xingshi.formal.task_bound_cognition_invalid_request")
        checked_hash(request["source_manifest_sha256"])
        checked_text(request["candidate_statement"], max_bytes=32768)
        for field in ("synonym_terms", "near_synonym_terms", "antonym_or_reverse_terms", "tags", "source_refs"):
            terms = request[field]
            if not isinstance(terms, list) or not (0 if field == "source_refs" else 1) <= len(terms) <= (128 if field == "source_refs" else 64) or any(not isinstance(term, str) for term in terms) or len(set(terms)) != len(terms):
                raise XingshiInvalidRequest("xingshi.formal.task_bound_cognition_invalid_request")
            for term in terms:
                checked_text(term, max_bytes=2048 if field == "source_refs" else 512)
                if term.strip() != term:
                    raise XingshiInvalidRequest("xingshi.formal.task_bound_cognition_invalid_request")
        if self._semantic_search is None:
            raise XingshiSourceConflict("xingshi.formal.task_bound_cognition_query_unavailable")
        snapshot_budget = checked_int(getattr(self._semantic_search, "max_snapshot_bytes", 512 * 1024 * 1024), minimum=1, maximum=512 * 1024 * 1024)
        record_budget = checked_int(getattr(self._semantic_search, "max_records", 1000000), minimum=1)
        rows, attempt, epoch = self._freeze_cognition_snapshot(scope, request, snapshot_budget, record_budget)
        evidence = {}
        snapshot = getattr(self._semantic_search, "snapshot", None)
        with snapshot(scope, records=rows) if snapshot is not None else nullcontext(self._semantic_search) as search:
            for lane, field in (("synonym", "synonym_terms"), ("near_synonym", "near_synonym_terms"), ("antonym_or_reverse", "antonym_or_reverse_terms")):
                hits = search.search(scope, request={"workspace_id": scope.workspace_id, "terms": copy.deepcopy(request[field]), "direction": "reverse_semantic" if lane == "antonym_or_reverse" else "semantic", "max_hits": 32769}, records=rows)
                if not isinstance(hits, list) or len(hits) > 32768:
                    raise XingshiInvalidRequest("xingshi.formal.task_bound_cognition_query_too_broad")
                seen = set()
                for hit in hits:
                    if not isinstance(hit, dict) or set(hit) != {"cognition_id", "score_micros"}:
                        raise XingshiIntegrityError()
                    identifier(hit["cognition_id"])
                    checked_int(hit["score_micros"], maximum=1000000)
                    if hit["cognition_id"] in seen:
                        raise XingshiIntegrityError()
                    seen.add(hit["cognition_id"])
                    evidence.setdefault(hit["cognition_id"], {})[lane + "_score_micros"] = hit["score_micros"]
        by_id = {row["cognition_id"]: row for row in rows}
        requested_tags = {value.lower() for value in request["tags"]}
        for row in rows:
            tags = row.get("tags")
            if tags is not None and (not isinstance(tags, list) or any(not isinstance(tag, str) for tag in tags)):
                raise XingshiIntegrityError("xingshi.formal.related_cognition_snapshot_incomplete")
            if requested_tags.intersection(value.lower() for value in tags or []):
                evidence.setdefault(row["cognition_id"], {})["tag"] = True
        if len(evidence) > 32768:
            raise XingshiInvalidRequest("xingshi.formal.task_bound_cognition_query_too_broad")
        cognitions = []
        for cognition_id, matched in sorted(evidence.items()):
            row = by_id.get(cognition_id)
            if row is None:
                raise XingshiIntegrityError("xingshi.formal.semantic_hit_not_in_snapshot")
            channels = [lane for lane in _CHANNELS if matched.get(lane if lane == "tag" else lane + "_score_micros") is not None]
            try:
                cognition = XingshiRelatedCognitionSnapshot.model_validate(
                    {key: row.get(key) for key in ("cognition_id", "content", "revision", "notes", "score", "tags")},
                    strict=True).model_dump(mode="json")
            except ValidationError as error:
                raise XingshiIntegrityError("xingshi.formal.related_cognition_snapshot_incomplete") from error
            cognitions.append({"cognition": cognition, "channels": channels, **{key: value for key, value in matched.items() if key != "tag"}})
        candidate = {key: copy.deepcopy(request[key]) for key in ("candidate_statement", "synonym_terms", "near_synonym_terms", "antonym_or_reverse_terms", "tags")}
        result = {"schema_version": 1, "candidate_digest_sha256": self._hash(candidate), "formal_run_id": request["formal_run_id"], "formal_step_id": request["formal_step_id"], "source_manifest_sha256": request["source_manifest_sha256"], "source_refs": copy.deepcopy(request["source_refs"]),
                  "workspace_cognition_epoch": epoch, "candidate": candidate, "candidate_cognition_count": len(cognitions), "channel_counts": {lane: sum(lane in item["channels"] for item in cognitions) for lane in _CHANNELS}, "related_input_utf8_byte_budget": _RESULT_BUDGET, "retained_cognitions_utf8_bytes": len(canonical_bytes(cognitions, self._canonical)), "related_input_complete": True, "coverage_rule": "complete_sorted_pages_v1", "cognitions": cognitions}
        result["result_sha256"] = self._hash(result)
        if len(canonical_bytes(result, self._canonical)) > _RESULT_BUDGET:
            raise XingshiInvalidRequest("xingshi.formal.task_bound_cognition_query_too_broad")
        with self._transaction(scope, "task_bound_cognition", write=False) as db:
            _, current = self._query_binding(db, scope, request)
            if current["attempt"] != attempt or self._cognition_epoch(db, scope) != epoch:
                raise XingshiSourceConflict("xingshi.formal.task_bound_cognition_binding_mismatch")
        return result

    def _all_entities(self, db, scope, dataset, *, limit=10000):
        table, key = DATASETS[dataset]
        rows = []
        for row in db.execute(f"SELECT {key} FROM {table} WHERE workspace_id=? ORDER BY {key}", (scope.workspace_id,)):
            rows.append(self._entity(db, scope, dataset, row[0]))
            if len(rows) > limit:
                raise XingshiInvalidRequest("xingshi.formal_table_view_too_large")
        return rows

    def freeze_task_inputs(self, scope, run_id):
        with self._transaction(scope, "freeze_task_inputs", write=False) as db:
            run = self._run(db, scope, run_id)
            self._eligible(db, scope, run)
            source = self._source(db, scope, run)
            if run["status"] != "running":
                raise XingshiSourceConflict("xingshi.formal.run_not_running")
            tables, subjects = None, None
            if run["task_kind"] == "daily_event":
                tables = {"events": self._all_entities(db, scope, "events")}
            elif run["task_kind"] == "daily_relationship_and_organization":
                people = self._all_entities(db, scope, "relationships")
                subjects = self._relationship_subjects(db, scope, source, people=people)
                tables = self._relationship_table_rows(db, scope, people)
            return {"formal_table_rows": tables, "relationship_subjects": subjects}

    def _relationship_table_rows(self, db, scope, people):
        organizations = self._all_entities(db, scope, "organizations")
        by_organization = {item["organization_id"]: item for item in organizations}
        by_person = {item["record_id"]: item for item in people}
        rows = db.execute("SELECT organization_id,person_record_id,record_json FROM social_organization_memberships WHERE workspace_id=? ORDER BY organization_id,person_record_id",
            (scope.workspace_id,)).fetchall()
        if len(rows) > 10000:
            raise XingshiInvalidRequest("xingshi.formal_table_view_too_large")
        memberships, by_member, counts = [], {}, {}
        for row in rows:
            item = json.loads(row["record_json"])
            if (item.get("workspace_id") != scope.workspace_id or item.get("organization_id") != row["organization_id"]
                    or item.get("person_record_id") != row["person_record_id"]):
                raise XingshiIntegrityError("xingshi.formal.membership_projection_mismatch")
            if row["organization_id"] not in by_organization or row["person_record_id"] not in by_person:
                raise XingshiIntegrityError("xingshi.formal.membership_target_missing")
            memberships.append(item)
            by_member.setdefault(item["person_record_id"], []).append(item)
            counts[item["organization_id"]] = counts.get(item["organization_id"], 0) + 1
        projected = []
        for item in memberships:
            organization, person = by_organization[item["organization_id"]], by_person[item["person_record_id"]]
            others = [{"organization_id": other["organization_id"], "title": by_organization[other["organization_id"]]["title"],
                "relation_label": other["relation_label"]} for other in by_member[item["person_record_id"]]
                if other["organization_id"] != item["organization_id"]]
            projected.append({"record_id": "membership:" + item["organization_id"] + ":" + item["person_record_id"],
                "organization_id": item["organization_id"], "organization_title": organization["title"],
                "person_record_id": item["person_record_id"], "person_id": person["person_id"],
                "objective_identity_attributes": copy.deepcopy(person["objective_identity_attributes"]),
                "relation_label": item["relation_label"], "notes": item.get("notes"),
                "other_organizations": sorted(others, key=lambda other: (other["title"], other["organization_id"])),
                "updated_at_unix_ms": item["updated_at_unix_ms"]})
        return {"organizations": [{**item, "record_id": item["organization_id"],
                "member_count": counts.get(item["organization_id"], 0)} for item in organizations],
            "organization_memberships": projected}

    def _relationship_subjects(self, db, scope, source, *, people=None):
        if source["source_kind"] != "formal_memory_bundle":
            raise XingshiIntegrityError("xingshi.formal_relationship_source_invalid")
        subjects, by_account = {}, {}
        for person in (self._all_entities(db, scope, "relationships") if people is None else people):
            if (not isinstance(person.get("person_id"), str) or not person["person_id"]
                    or type(person.get("revision")) is not int or person["revision"] < 1):
                raise XingshiIntegrityError("xingshi.formal.relationship_subject_identity_invalid")
            if not isinstance(person.get("channel_identity_index"), dict):
                raise XingshiIntegrityError("xingshi.formal.relationship_subject_channels_invalid")
            self._check_accounts(db, scope, person)
            values = {key: copy.deepcopy(person.get(key, {} if key in {"objective_identity_attributes", "channel_identities"} else [] if key in {"objective_relationships", "subjective_relationships", "knowledge_and_experiences", "person_relationships"} else 0 if key == "subjective_affinity" else "")) for key in _SUBJECT_FIELDS}
            if person.get("temporary_notes") is not None:
                values["temporary_notes"] = person["temporary_notes"]
            identity = "person:" + person["person_id"]
            names = sorted({value for value in person["objective_identity_attributes"].values() if isinstance(value, str) and value.strip()})
            subject = {"sort_key": identity, "candidate_id": "candidate_existing_" + hashlib.sha256(person["record_id"].encode()).hexdigest()[:32], "person_id": person["person_id"], "revision": person["revision"], "channel_identity_index": copy.deepcopy(person["channel_identity_index"]), "current_channel_identity_index": copy.deepcopy(person["channel_identity_index"]), "names": names, "current_values": values}
            subjects[identity] = subject
            for key, value in person["channel_identity_index"].items():
                if key in by_account:
                    raise XingshiIntegrityError("xingshi.formal.relationship_subject_duplicate_account")
                by_account[key] = (value, subject)
        for member in source["receipt"]["bundle"]["organizer_input_manifest"]["members"]:
            zones = member["organizer_input"]["zones"]
            actor = zones["source_identity"]["actor"]
            if actor.get("kind") != "human" or not isinstance(actor.get("channel_account_id"), str) or not actor["channel_account_id"].strip():
                continue
            account = actor["channel_account_id"]
            ingress, endpoint = zones["path"]["ingress_domain"], zones["path"]["stable_endpoint"]
            account_key = "account_" + hashlib.sha256((ingress + "\0" + endpoint + "\0" + account).encode()).hexdigest()[:32]
            current = by_account.get(account_key)
            if current is not None and current[0] != account:
                raise XingshiIntegrityError("xingshi.formal.relationship_subject_source_account_mismatch")
            name = actor.get("display_name_snapshot")
            names = [name] if isinstance(name, str) and name.strip() else []
            if current is not None:
                current[1]["names"] = sorted(set(current[1]["names"] + names))
                continue
            identity = "candidate:" + account_key
            group = channel_identity_group_key(ingress, endpoint)
            details = {"account_ids": [{"account_id": account, "account_key": account_key, "ingress_domain": ingress, "stable_endpoint": endpoint}], "nicknames": names, "attributes": {}}
            if identity in subjects:
                existing = subjects[identity]
                old = existing["current_values"]["channel_identities"][group]
                if old["account_ids"] != details["account_ids"]:
                    raise XingshiIntegrityError("xingshi.formal.relationship_subject_candidate_account_mismatch")
                old["nicknames"] = sorted(set(old["nicknames"] + names))
                existing["names"] = sorted(set(existing["names"] + names))
            else:
                subjects[identity] = {"sort_key": identity, "candidate_id": "candidate_" + account_key, "person_id": None, "revision": None, "channel_identity_index": {account_key: account}, "current_channel_identity_index": {}, "names": names, "current_values": {"channel_identities": {group: details}}}
            if len(subjects) > 10000:
                raise XingshiInvalidRequest("xingshi.formal.relationship_freeze_limit_exceeded")
        return {"subjects": [subject for _, subject in sorted(subjects.items())]}

    def freeze_daily_self_reflection_evidence(self, scope, run_id, target_revision, evidence_week_start_unix_ms, window_start_unix_ms, window_end_exclusive_unix_ms):
        checked_int(target_revision, minimum=1)
        checked_int(evidence_week_start_unix_ms, minimum=1)
        checked_int(window_start_unix_ms, minimum=1)
        checked_int(window_end_exclusive_unix_ms, minimum=1)
        if evidence_week_start_unix_ms >= window_end_exclusive_unix_ms or window_start_unix_ms >= window_end_exclusive_unix_ms:
            raise XingshiInvalidRequest()
        with self._transaction(scope, "reflection_evidence", write=False) as db:
            run = self._run(db, scope, run_id)
            selection = run.get("source_selection")
            selected_end = run["window_end_exclusive_unix_ms"]
            if run.get("trigger_kind") == "manual" and isinstance(selection, dict) and "end_before" in selection:
                selected_end = min(selected_end, normalize_selection(selection, run)[2])
            if (run["task_kind"] != "daily_cognition_and_temporary_knowledge"
                    or window_end_exclusive_unix_ms not in (run["window_end_exclusive_unix_ms"], selected_end)):
                raise XingshiSourceConflict("xingshi.formal.reflection_binding_mismatch")
            records, supporting, total_bytes = [], [], 0
            eligibility = self.memory_store._process_eligibility(db, scope,
                verification_context=self._verification_context(db, scope))
            for key in db.execute("SELECT canonical_memory_id FROM formal_memory_records WHERE workspace_id=? AND experienced_at_unix_ms>=? AND experienced_at_unix_ms<? AND is_model_visible=1 ORDER BY experienced_at_unix_ms,canonical_memory_id", (scope.workspace_id, window_start_unix_ms, window_end_exclusive_unix_ms)):
                verified_record = eligibility.read_verified(key[0])
                if not eligibility.process_eligible(verified_record):
                    continue
                record = self._reflection_memory_record(db, scope, key[0])
                records.append(record)
                total_bytes += len(canonical_bytes(record, self._canonical))
                if len(records) > 100000 or total_bytes > 512 * 1024 * 1024:
                    raise XingshiInvalidRequest("xingshi.formal.reflection_evidence_too_large")
            for event in self._all_entities(db, scope, "events", limit=100000):
                if event.get("mutation_id") is not None:
                    identifier(event.get("mutation_origin_run_id"))
                    if event.get("mutation_origin_step_id") != event["mutation_id"]:
                        raise XingshiIntegrityError("xingshi.business.event_origin_mismatch")
                    refs, sources = self._direct_sources(db, scope, event["source_refs"])
                    if (refs != event["source_refs"] or event.get("start_memory_ref") != sources[0][1]
                            or event.get("experienced_start_unix_ms") != sources[0][0]
                            or event.get("experienced_end_unix_ms") != sources[-1][0]):
                        raise XingshiIntegrityError("xingshi.business.event_source_mismatch")
                    start, end = sources[0][0], sources[-1][0] + 1
                    eligible = evidence_week_start_unix_ms <= start < end <= window_end_exclusive_unix_ms
                else:
                    origin = self._run(db, scope, event["origin_run_id"])
                    start, end = origin["window_start_unix_ms"], origin["window_end_exclusive_unix_ms"]
                    eligible = origin["task_kind"] == "daily_event" and origin["status"] in {"completed", "completed_noop"} and evidence_week_start_unix_ms <= start < window_end_exclusive_unix_ms
                    if eligible and window_end_exclusive_unix_ms != run["window_end_exclusive_unix_ms"]:
                        _, sources = self._direct_sources(db, scope, event["source_refs"])
                        eligible = bool(sources) and sources[-1][0] < window_end_exclusive_unix_ms
                if eligible:
                    keys = ("record_id", "summary", "notes", "score", "occurred_week", "source_refs", "origin_run_id", "origin_step_id", "origin_item_index", "mutation_id", "mutation_origin_run_id", "mutation_origin_step_id", "revision", "created_at_unix_ms", "updated_at_unix_ms")
                    payload = {key: copy.deepcopy(event.get(key)) for key in keys}
                    payload.update(window_start_unix_ms=start, window_end_exclusive_unix_ms=end)
                    supporting.append({"evidence_kind": "daily_event", "record_ref": f"daily-event:{event['record_id']}:r{event['revision']}", "payload": payload})
            supporting.sort(key=lambda item: (item["payload"]["window_start_unix_ms"], item["payload"]["record_id"]))
            for kind in ("weekly", "monthly", "yearly"):
                rows = [row for row in self._all_entities(db, scope, kind + "_journals", limit=100000) if row["updated_at_unix_ms"] < window_end_exclusive_unix_ms]
                if rows:
                    row = max(rows, key=lambda value: (value["period_end"], value["updated_at_unix_ms"], value["journal_id"]))
                    keys = ("journal_id", "title", "content", "period_start", "period_end", "last_month_plan_review", "new_month_plan", "source_refs", "origin_run_id", "origin_step_id", "mutation_id", "mutation_origin_run_id", "mutation_origin_step_id", "revision", "created_at_unix_ms", "updated_at_unix_ms")
                    supporting.append({"evidence_kind": kind + "_journal", "record_ref": f"{kind}-journal:{row['journal_id']}:r{row['revision']}", "payload": {key: copy.deepcopy(row.get(key)) for key in keys}})
            total_bytes += sum(len(canonical_bytes(record, self._canonical)) for record in supporting)
            if len(records) + len(supporting) > 100000 or total_bytes > 512 * 1024 * 1024:
                raise XingshiInvalidRequest("xingshi.formal.reflection_evidence_too_large")
            result = {"schema_version": 2, "workspace_id": scope.workspace_id, "run_id": run_id, "target_revision": target_revision, "evidence_week_start_unix_ms": evidence_week_start_unix_ms, "window_start_unix_ms": window_start_unix_ms, "window_end_exclusive_unix_ms": window_end_exclusive_unix_ms, "records": records, "supporting_records": supporting}
            result["source_fingerprint_sha256"] = self._hash(result)
            return result

    def _reflection_memory_record(self, db, scope, memory_id):
        row = db.execute("SELECT * FROM formal_memory_records WHERE workspace_id=? AND canonical_memory_id=?", (scope.workspace_id, memory_id)).fetchone()
        row = self.memory_store._storage_row(db, row)
        revision = db.execute("SELECT * FROM formal_memory_revisions WHERE workspace_id=? AND canonical_memory_id=? AND revision=?", (scope.workspace_id, memory_id, row["revision"])).fetchone()
        input_row = db.execute("SELECT organizer_input_json FROM formal_memory_organizer_inputs WHERE workspace_id=? AND canonical_memory_id=? AND input_revision=?", (scope.workspace_id, memory_id, revision["organizer_input_revision"])).fetchone()
        receipt = db.execute("SELECT receipt_json FROM formal_memory_source_receipts WHERE workspace_id=? AND canonical_memory_id=?", (scope.workspace_id, memory_id)).fetchone()
        keys = ("experienced_at_unix_ms", "memory_kind", "content", "importance", "source_thread_id", "source_run_id", "source_event_id", "origin_m01_seq", "origin_m01_information_id", "origin_m01_final_hash", "origin_m01_journal_content_hash", "revision", "created_at_unix_ms", "updated_at_unix_ms", "canonical_memory_id", "zone_schema_version", "memory_type")
        result = {key: row[key] for key in keys}
        result["source_path_ref"] = row["memory_channel_scope_id"]
        result["is_core"] = bool(row["is_core"])
        for output, storage in (("context", "context_json"), ("source_refs", "source_refs_json"), ("final_standard_information", "final_standard_information_json"), ("path", "path_json"), ("source_identity", "source_identity_json"), ("body_parts", "body_parts_json"), ("relations", "relations_json")):
            result[output] = json.loads(row[storage]) if row[storage] is not None else None
        result["memory_status"] = {"state": row["memory_status"], "objective_report": json.loads(row["status_report_json"]) if row["status_report_json"] else None}
        result["source_receipt"] = json.loads(receipt[0])
        result["organizer_input"] = {**json.loads(self.memory_store._storage_input(db, scope.workspace_id,
            memory_id, revision["organizer_input_revision"], input_row[0])), "final_standard_information": result["final_standard_information"]}
        result["initial_revision"] = json.loads(revision["revision_json"])
        return result
