"""Manual entry policy over real finalized runs, never a second progress ledger."""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from mobile_formal_admission import MEMORY_PERIOD_KINDS, first_memory_at, memory_period_reason
from xingshi_business_contracts import DAILY_KINDS, MODEL_KINDS, period_window
from xingshi_contracts import checked_int

DAILY_INTERVAL_MS = 22 * 60 * 60 * 1000


def manual_period(kind, now, zone):
    day = datetime.fromtimestamp(checked_int(now, minimum=1) / 1000, ZoneInfo(zone)).date()
    if kind == "weekly_journal":
        year, week, _ = (day - timedelta(days=7)).isocalendar()
        return f"{year:04d}-W{week:02d}"
    if kind == "monthly_journal":
        previous = day.replace(day=1) - timedelta(days=1)
        return f"{previous.year:04d}-{previous.month:02d}"
    if kind == "yearly_journal":
        return f"{day.year:04d}"
    if kind in DAILY_KINDS:
        return day.isoformat()
    raise ValueError("xingshi.formal.manual_task_unavailable")


def manual_cutoff(kind, period, now, zone):
    return min(checked_int(now, minimum=1) + 1, period_window(kind, period, zone)[1])


def completed_projection(business, scope, run_id):
    return business.get_completed_projection(scope, run_id)


def manual_chains(host, *, now=None):
    root = getattr(host, "original_host", host)
    now = checked_int(root.now() if now is None else now, minimum=1)
    scopes = (host.scope,) if hasattr(host, "original_host") else root.cognition_scopes
    records = {kind: [] for kind in MODEL_KINDS}
    source_reasons = {kind: [] for kind in MEMORY_PERIOD_KINDS}
    periods = {}
    for scope in scopes:
        view = root.cognition_view(scope)
        business = view.ensure_business()
        with business._transaction(scope, "manual_read", write=False) as db:
            zone = db.execute("SELECT timezone_name FROM formal_settings WHERE workspace_id=?",
                (scope.workspace_id,)).fetchone()[0]
            first_memory = first_memory_at(db, scope.workspace_id)
            for kind in MODEL_KINDS:
                target = manual_period(kind, now, zone)
                if kind in MEMORY_PERIOD_KINDS:
                    source_reasons[kind].append(memory_period_reason(kind, target, zone, first_memory))
                # Two bounded reads cover the most recent success and the target
                # period, including an older receipted target after a newer run.
                ids = {row[0] for row in db.execute("""SELECT r.run_id FROM formal_runs r
                    JOIN run_receipts receipt ON receipt.run_id=r.run_id
                    WHERE r.workspace_id=? AND r.task_kind=? AND r.status IN ('completed','completed_noop')
                    ORDER BY json_extract(receipt.record_json,'$.completed_at_unix_ms') DESC,r.run_id LIMIT 1""",
                    (scope.workspace_id, kind))}
                ids.update(row[0] for row in db.execute("""SELECT r.run_id FROM formal_runs r
                    JOIN run_receipts receipt ON receipt.run_id=r.run_id
                    WHERE r.workspace_id=? AND r.task_kind=? AND r.period_key=?
                    AND r.status IN ('completed','completed_noop')
                    ORDER BY json_extract(receipt.record_json,'$.completed_at_unix_ms') DESC,r.run_id LIMIT 1""",
                    (scope.workspace_id, kind, target)))
                if scope == root.cognition_scope or kind not in periods:
                    periods[kind] = target
                for run_id in ids:
                    records[kind].append((business._completed_projection(db, scope, run_id), target))
    result = []
    for kind in MODEL_KINDS:
        successes = records[kind]
        latest = max((item for item, _ in successes),
            key=lambda item: item["last_completed_at_unix_ms"], default=None)
        reason = None
        if kind in DAILY_KINDS:
            if latest and now - latest["last_completed_at_unix_ms"] <= DAILY_INTERVAL_MS:
                reason = "xingshi.formal.manual_interval_too_short"
        elif any(item["period_key"] == target for item, target in successes):
            reason = "xingshi.formal.manual_period_completed"
        elif kind in MEMORY_PERIOD_KINDS and all(source_reasons[kind]):
            reason = ("xingshi.formal.period_before_first_memory"
                if "xingshi.formal.period_before_first_memory" in source_reasons[kind]
                else "xingshi.formal.first_memory_missing")
        result.append({"task_kind": kind, "period_key": periods[kind], "eligible": reason is None,
            "reason_code": reason, "last_completed_at_unix_ms": latest["last_completed_at_unix_ms"] if latest else None,
            "organized_through_unix_ms": max((item["organized_through_unix_ms"] for item, _ in successes), default=None)})
    return result


def manual_ui_snapshot(host, run_id=None):
    value = host.manual_status(run_id)
    if not host._closed and value.get("reason_code") != "xingshi.formal.auth_scope_changed":
        value.update(chains=manual_chains(host), checked_at_unix_ms=host.now())
        if run_id is None:
            root = getattr(host, "original_host", host)
            workspaces = tuple(scope.workspace_id for scope in root.cognition_scopes)
            with root.identity.authenticated_operation(), root.database.transaction(write=False) as db:
                from mobile_formal_coordinator import CURRENT_FORMAL_POLICY_VERSION, _INVOCATION_TABLES
                tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                registrations = ["SELECT workspace_id,run_id,record_json FROM " + table
                    for table in _INVOCATION_TABLES if table in tables]
                unfinished = "job.state NOT IN ('succeeded','failed','cancelled') OR r.status IN ('pending','running')"
                if registrations:
                    # Queue/business terminal state does not prove publication
                    # or process cleanup. Read only persisted owned exit facts.
                    cleanup = " OR ".join("(json_extract(invocation.record_json,'$." + field + "') GLOB 'pending_*'"
                        " OR json_extract(invocation.record_json,'$." + field + "') IN ('retained','retained_unknown','unknown'))"
                        for field in ("process_cleanup_state", "boundary_cleanup_state", "terminal_exit_state", "boundary_complete_state"))
                    required = "json_extract(invocation.record_json,'$.managed_policy_version')=" + str(CURRENT_FORMAL_POLICY_VERSION)
                    required += " AND json_extract(invocation.record_json,'$.ticket.job_id')=r.job_id"
                    required += " AND json_extract(invocation.record_json,'$.boundary_begin_state')='boundary_recorded'"
                    required += " AND ((r.status IN ('completed','completed_noop') AND ("
                    required += "coalesce(json_extract(invocation.record_json,'$.boundary_complete_state'),'')<>'boundary_recorded'"
                    required += " OR coalesce(json_extract(invocation.record_json,'$.boundary_cleanup_state'),'')<>'released'))"
                    required += " OR (r.status IN ('blocked','failed','cancelled') AND ("
                    required += "coalesce(json_extract(invocation.record_json,'$.terminal_exit_state'),'')<>'boundary_recorded'"
                    required += " OR coalesce(json_extract(invocation.record_json,'$.process_cleanup_state'),'')<>'released')))"
                    cleanup += " OR (" + required + ")"
                    unfinished += " OR EXISTS (SELECT 1 FROM (" + " UNION ALL ".join(registrations) + ") invocation"
                    unfinished += " WHERE invocation.workspace_id=r.workspace_id AND invocation.run_id=r.run_id AND (" + cleanup + "))"
                active = db.execute("""SELECT r.run_id FROM formal_runs r
                    JOIN xingshi_job_queue job ON job.job_id=r.job_id AND job.workspace_id=r.workspace_id
                    WHERE r.workspace_id IN (""" + ",".join("?" for _ in workspaces) + """ )
                    AND (""" + unfinished + ") ORDER BY r.rowid DESC LIMIT 1", workspaces).fetchone()
            if active:
                value["run"] = root._data_view_for_formal_run(active[0]).ensure_manual_coordinator(execution=False).status(active[0])
    return value
