"""Local cold-start exclusions, never a source seal or execution permission."""
from __future__ import annotations

import json
from pathlib import Path
import sqlite3

from core.beichen_hub.agent_tasks.repository import SQLiteAgentTaskRepository
from mobile_workbench_feedback_validation import WorkbenchFeedbackValidator

from .contracts import digest, fail
from .store import WorkspaceStore


class ColdReproofIndex:
    """A cleanup-only index; current authority and the original CAS still apply."""

    def __init__(self, owner, runs):
        self.owner, self.runs = owner, runs
        self.roots, self.callbacks, self.bindings = {}, {}, {}
        self.report_tasks = {}
        self.feedback_mappings = {}
        self._considered = set()
        self.store = None
        with owner.host.database.transaction(write=False) as connection:
            exists = connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                "AND name='mobile_workspace_admissions'").fetchone()
        if exists is None:
            return
        self.store = WorkspaceStore(owner.host)

    def consider(self, record):
        """Called only by the original cleanup's bounded actual candidates."""
        if self.store is None or record.root_event.source.metadata.get("mobile_workspace") is None:
            return
        if record.root_event.metadata.get("beichen_agent_task_feedback") is True:
            self._consider_feedback(record)
        else:
            self._consider_root(record)

    def _consider_root(self, record):
        run_id = str(record.state.run_id)
        if run_id in self._considered:
            return
        self._considered.add(run_id)
        with self.store.database.transaction(write=False) as connection:
            row = connection.execute("SELECT * FROM mobile_workspace_admissions WHERE run_id=?", (run_id,)).fetchone()
        if row is None:
            return
        source = self.store._source(row, json.loads(row["binding_json"]))
        checked = self.store.source_for_event(record.root_event, inspect_only=True)
        if checked is None or checked.run_id != run_id:
            fail("run_binding_invalid")
        if not source.has_native_person_basis or source._selector_source_json is None:
            return
        self.store.require_selector_evidence(source, json.loads(source._selector_source_json))
        with self.runs._database.transaction() as connection:
            audit_table = connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                "AND name='mobile_cold_start_abandoned_runs'").fetchone()
            if audit_table and connection.execute("SELECT 1 FROM mobile_cold_start_abandoned_runs WHERE run_id=?",
                    (run_id,)).fetchone():
                return
            validator = WorkbenchFeedbackValidator(self.runs, SQLiteAgentTaskRepository(self.runs._database))
            original = validator._read_run(connection, run_id)
            inbound = connection.execute("SELECT * FROM inbound_events WHERE event_id=? OR deduplication_key=?",
                (record.root_event.event_id, record.root_event.deduplication_key)).fetchall()
            if (original != record or len(inbound) != 1 or inbound[0]["run_id"] != run_id
                    or validator._read_event(inbound[0]) != record.root_event):
                fail("run_binding_invalid")
            waiting = connection.execute("SELECT * FROM agent_tasks WHERE owner_run_id=? AND status='waiting'",
                (run_id,)).fetchall()
        retained = self._stored_reports(record)
        if any(task["task_id"] not in retained for task in waiting):
            return
        self.roots[run_id] = (record, dict(row))
        for task_id, (task, binding) in retained.items():
            self.report_tasks[task_id] = task
            self.bindings[task_id] = binding

    def _stored_reports(self, record):
        from workbench_beichen_gateway import StandardTaskSubmitRequest, StandardTaskSubmitResponse, TerminalReport
        path = self.owner.root / "beichen-workbench" / "bindings.sqlite3"
        if not path.is_file():
            return {}
        result = {}
        filename = str(path.resolve())
        if filename.startswith("\\\\?\\"):
            filename = filename[4:]
        with sqlite3.connect(Path(filename).as_uri() + "?mode=ro", uri=True) as connection:
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA query_only=ON")
            scope = self.owner.scope
            rows = connection.execute("SELECT * FROM workbench_bindings WHERE person_id=? AND workspace_id=? "
                "AND json_extract(binding_json,'$.request.owner_run_id')=? AND acknowledged=0",
                (scope.person_id, scope.workspace_id, str(record.state.run_id))).fetchall()
            for row in rows:
                if not all(row[name] for name in ("request_json", "submission_json", "execution_ref", "report_json")):
                    continue
                binding = json.loads(row["binding_json"])
                request = StandardTaskSubmitRequest.model_validate_json(row["request_json"])
                submission = StandardTaskSubmitResponse.model_validate_json(row["submission_json"])
                report = TerminalReport.model_validate_json(row["report_json"])
                task = SQLiteAgentTaskRepository(self.runs._database).get(row["local_task_id"])
                if (task is None or task.task_kind != "workbench_task"
                        or str(task.owner_run_id) != str(record.state.run_id)
                        or binding["local_task_id"] != task.task_id
                        or binding["session_id"] != record.root_event.session.session_id
                        or binding["owner_event_sha256"] != digest(record.root_event.model_dump(mode="json"))
                        or task.logical_work_thread_ref is None
                        or binding["request"]["logical_work_thread_ref"] != task.logical_work_thread_ref.model_dump(mode="json")
                        or task.business_target_ref != binding["request"]["business_target_ref"]
                        or task.task_summary != binding["request"]["task_summary"][:4096]
                        or not submission.admitted or submission.execution_ref != row["execution_ref"]
                        or row["execution_ref"] != report.execution_ref
                        or request.caller_idempotency_key != binding["caller_idempotency_key"]
                        or request.caller_idempotency_key != submission.caller_idempotency_key
                        or request.external_task_ref != binding["external_task_ref"]
                        or request.external_task_ref != report.external_task_ref
                        or request.goal != binding["request"]["task_summary"]
                        or request.task_port_ref != submission.task_port_ref
                        or request.task_port_ref != report.task_port_ref or request.task_port_ref != "port:beichen"
                        or connection.execute("SELECT 1 FROM workbench_abandoned_bindings WHERE person_id=? "
                            "AND workspace_id=? AND local_task_id=?", (scope.person_id, scope.workspace_id, task.task_id)).fetchone()):
                    fail("feedback_binding_changed")
                result[task.task_id] = (task, dict(row))
        return result

    def _consider_feedback(self, record):
        if self.runs._database.read_one("SELECT 1 FROM mobile_cold_start_abandoned_runs WHERE run_id=?",
                (str(record.state.run_id),)):
            return
        tasks = SQLiteAgentTaskRepository(self.runs._database)
        rows = self.runs._database.read_all("SELECT * FROM agent_tasks WHERE feedback_event_id=?",
            (record.root_event.event_id,))
        if len(rows) != 1:
            fail("feedback_task_mismatch")
        task = tasks._decode(rows[0])
        if not task.status.terminal or task.feedback_accepted_at is None:
            return
        self._consider_root(self.runs.get(str(task.owner_run_id)))
        path = self.owner.root / "beichen-workbench" / "bindings.sqlite3"
        if not path.is_file() or str(task.owner_run_id) not in self.roots:
            return
        filename = str(path.resolve())
        if filename.startswith("\\\\?\\"):
            filename = filename[4:]
        with sqlite3.connect(Path(filename).as_uri() + "?mode=ro", uri=True) as bindings:
            bindings.row_factory = sqlite3.Row
            bindings.execute("PRAGMA query_only=ON")
            tasks = SQLiteAgentTaskRepository(self.runs._database)
            validator = WorkbenchFeedbackValidator(self.runs, tasks)
            with self.runs._database.transaction() as connection:
                rows = connection.execute("SELECT t.*,e.run_id AS feedback_run_id FROM agent_tasks t "
                    "JOIN inbound_events e ON e.event_id=t.feedback_event_id WHERE t.feedback_accepted_at IS NOT NULL "
                    "AND t.task_kind='workbench_task' AND t.task_id=?", (task.task_id,)).fetchall()
                for row in rows:
                    if row["owner_run_id"] not in self.roots:
                        continue
                    task = tasks._decode(row)
                    if row["feedback_run_id"] != str(record.state.run_id):
                        fail("feedback_binding_changed")
                    data = validator.validate_in_transaction(connection, record.root_event,
                        expected_task=task, expected_feedback_run_id=str(record.state.run_id))
                    scope = self.owner.scope
                    binding = bindings.execute("SELECT * FROM workbench_bindings WHERE person_id=? "
                        "AND workspace_id=? AND local_task_id=?", (scope.person_id, scope.workspace_id, task.task_id)).fetchone()
                    mapped = bindings.execute("SELECT * FROM workbench_feedback_runs WHERE person_id=? "
                        "AND workspace_id=? AND run_id=?", (scope.person_id, scope.workspace_id, str(record.state.run_id))).fetchone()
                    if binding is None or mapped is None:
                        continue
                    payload = json.loads(binding["binding_json"])
                    if (payload["local_task_id"] != task.task_id
                            or payload["request"]["owner_run_id"] != str(task.owner_run_id)
                            or payload["session_id"] != data.owner.root_event.session.session_id
                            or payload["owner_event_sha256"] != digest(data.owner.root_event.model_dump(mode="json"))
                            or task.logical_work_thread_ref is None
                            or payload["request"]["logical_work_thread_ref"] != task.logical_work_thread_ref.model_dump(mode="json")
                            or task.business_target_ref != payload["request"]["business_target_ref"]
                            or task.task_summary != payload["request"]["task_summary"][:4096]
                            or mapped["local_task_id"] != task.task_id or mapped["event_id"] != record.root_event.event_id
                            or mapped["event_sha256"] != digest(record.root_event.model_dump(mode="json"))
                            or bindings.execute("SELECT 1 FROM workbench_abandoned_bindings WHERE person_id=? "
                                "AND workspace_id=? AND local_task_id=?", (scope.person_id, scope.workspace_id, task.task_id)).fetchone()):
                        fail("feedback_binding_changed")
                    self.callbacks[str(record.state.run_id)] = (record, task)
                    self.bindings[task.task_id] = dict(binding)
                    self.feedback_mappings[str(record.state.run_id)] = dict(mapped)

    def _binding_unchanged(self, task_id, feedback_run_id=None):
        filename = str((self.owner.root / "beichen-workbench" / "bindings.sqlite3").resolve())
        if filename.startswith("\\\\?\\"):
            filename = filename[4:]
        with sqlite3.connect(Path(filename).as_uri() + "?mode=ro", uri=True) as connection:
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA query_only=ON")
            scope = self.owner.scope
            row = connection.execute("SELECT * FROM workbench_bindings WHERE person_id=? "
                "AND workspace_id=? AND local_task_id=?", (scope.person_id, scope.workspace_id, task_id)).fetchone()
            if row is None or dict(row) != self.bindings[task_id]:
                fail("feedback_binding_changed")
            if feedback_run_id is not None:
                row = connection.execute("SELECT * FROM workbench_feedback_runs WHERE person_id=? "
                    "AND workspace_id=? AND run_id=?", (scope.person_id, scope.workspace_id, feedback_run_id)).fetchone()
                if row is None or dict(row) != self.feedback_mappings[feedback_run_id]:
                    fail("feedback_binding_changed")

    def contains(self, record):
        self.owner._assert_live()
        run_id = str(record.state.run_id)
        saved = self.roots.get(run_id)
        if saved is not None:
            if record != saved[0]:
                fail("reproof_source_changed")
            with self.store.database.transaction(write=False) as connection:
                row = connection.execute("SELECT * FROM mobile_workspace_admissions WHERE run_id=?", (run_id,)).fetchone()
            if row is None or dict(row) != saved[1]:
                fail("reproof_source_changed")
            source = self.store.source_for_event(record.root_event, inspect_only=True)
            self.store.require_selector_evidence(source, json.loads(source._selector_source_json))
            for task in self.report_tasks.values():
                if str(task.owner_run_id) == run_id:
                    if SQLiteAgentTaskRepository(self.runs._database).get(task.task_id) != task:
                        fail("feedback_binding_changed")
                    self._binding_unchanged(task.task_id)
            return True
        saved = self.callbacks.get(run_id)
        if saved is None:
            return False
        if record != saved[0] or not self.contains(self.runs.get(str(saved[1].owner_run_id))):
            fail("feedback_binding_changed")
        self._binding_unchanged(saved[1].task_id, run_id)
        with self.runs._database.transaction() as connection:
            WorkbenchFeedbackValidator(self.runs, SQLiteAgentTaskRepository(self.runs._database)).validate_in_transaction(
                connection, record.root_event, expected_task=saved[1], expected_feedback_run_id=run_id)
        return True

    def contains_binding(self, row):
        saved = self.bindings.get(row["local_task_id"])
        if saved is None:
            return False
        actual = {name: row[name] for name in saved}
        if actual != saved:
            fail("feedback_binding_changed")
        task = self.report_tasks.get(row["local_task_id"])
        if task is not None:
            return self.contains(self.runs.get(str(task.owner_run_id)))
        return any(task.task_id == row["local_task_id"] and self.contains(self.runs.get(run_id))
            for run_id, (_, task) in self.callbacks.items())
