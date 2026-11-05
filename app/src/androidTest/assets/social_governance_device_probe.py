"""Registered identity + original social password commands; test APK only.

Direct user approval call_vPqWcuSMs2FJlMu3mPXreEiV: own test group only.
No new identity/person/admin, direct DB writes, authority DTO, model or retry.
The caller supplies the approved password; it is never returned or logged.
"""
import json
import re

_TOKEN = re.compile(r"^[0-9a-f]{32}$")
_CODE = re.compile(r"^[A-Za-z][A-Za-z0-9_.-]{1,127}$")
_BINDING = ("identity_directory", "formal_person_id", "workspace_database_key",
    "native_principal_id", "auth_session_id", "generation", "device_id")


class ProbeFailure(Exception):
    def __init__(self, code):
        self.code = code if isinstance(code, str) and _CODE.fullmatch(code) else "probe.social.failed"
        super().__init__(self.code)


class KnownReject(ProbeFailure):
    pass


def _canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


class _Probe:
    def __init__(self, password, token):
        import android_bridge as bridge
        self.bridge, self.password = bridge, password
        self.name, self.prompt = "YichenSocialProbe-" + token, "Test-only empty-permission group " + token
        self.group_id, self.last_group, self.deleted, self.write_unknown = None, None, False, False
        self.report = {"test_only": True, "scope": "registered_original_social_password_commands",
            "network_calls_initiated": 0, "paid_calls": 0, "password_logged": False,
            "identity_created": False, "person_created": False, "admin_created": False,
            "checks": [], "fixture_group_removed": False, "cleanup_unknown": False, "passed": False}
        self.phase = "preflight"
        initial = json.loads(bridge.identity_status())
        if (not initial.get("authenticated") or not initial.get("formal_ready")
                or initial.get("backup_confirmation_required")):
            raise ProbeFailure("probe.social.registered_identity_required")
        self.binding = tuple(initial[key] for key in _BINDING)
        self.identity_snapshot = initial
        with bridge._lock:
            self.owner = bridge._owner
            self.host = (bridge._ensure_formal_host() if self.owner is None
                else bridge._require_owner().formal_host)
        self.report["model_owner_present"] = self.owner is not None

    def same(self):
        status = json.loads(self.bridge.identity_status())
        if (not status.get("authenticated") or not status.get("formal_ready")
                or tuple(status.get(key) for key in _BINDING) != self.binding):
            raise ProbeFailure("probe.social.actual_identity_changed")
        with self.bridge._lock:
            if self.bridge._owner is not self.owner:
                raise ProbeFailure("probe.social.actual_owner_changed")
            host = (self.bridge._ensure_formal_host() if self.owner is None
                else self.bridge._require_owner().formal_host)
            if host is not self.host:
                raise ProbeFailure("probe.social.actual_formal_host_changed")

    def call(self, operation, payload, *, writing=False):
        self.same()
        try:
            raw = self.bridge.component_invoke("social", operation, json.dumps(payload, ensure_ascii=False))
            value = json.loads(raw)
            self.same()
            if type(value) is not dict:
                raise ValueError("unexpected original response shape")
        except Exception as error:
            if writing:
                self.write_unknown = True
            raise ProbeFailure("probe.social.original_response_unknown") from error
        failure = value.get("_host_error")
        if failure:
            if type(failure) is not dict:
                if writing:
                    self.write_unknown = True
                raise ProbeFailure("probe.social.original_response_unknown")
            code = failure.get("code")
            if (isinstance(code, str) and (code.startswith("governance_credential.") or code.startswith("identity.")
                    or code in {"xingshi.formal.invalid_request", "xingshi.formal.invalid_transition",
                        "xingshi.formal.conflict", "xingshi.formal.not_found", "mobile.social.request_invalid",
                        "mobile.social.authorization_failed"})):
                raise KnownReject(code)
            if writing:
                self.write_unknown = True
            raise ProbeFailure(code)
        return value

    def rows(self, dataset):
        output, offset, total = [], 0, None
        for _ in range(10):
            page = self.call("page", {"dataset": dataset, "limit": 100, "offset": offset})
            if (type(page.get("total")) is not int or type(page.get("records")) is not list
                    or page["offset"] != offset or page["limit"] != 100 or not 0 <= page["total"] <= 1000):
                raise ProbeFailure("probe.social.page_shape_or_budget")
            if total is None:
                total = page["total"]
            if total != page["total"]:
                raise ProbeFailure("probe.social.concurrent_page_change")
            output.extend(page["records"])
            if len(output) == total:
                return output
            if not page["records"] or len(output) > total:
                raise ProbeFailure("probe.social.page_incomplete")
            offset += len(page["records"])
        raise ProbeFailure("probe.social.page_budget")

    def projection(self):
        # Unchanged native rows also carry the moving global CAS revision.
        return {dataset: sorted(({key: value for key, value in row.items() if key != "governance_revision"}
                for row in self.rows(dataset)), key=_canonical) for dataset in ("groups", "persons", "admins")}

    def snapshot(self):
        return self.call("snapshot", {})

    def receipts(self):
        self.same()
        host = self.host
        if self.owner is not None:
            repository = self.owner.governance_repository
            if repository.database is not host.database or repository.identity is not host.identity:
                raise ProbeFailure("probe.social.actual_repository_mismatch")
        # Count consumed original business receipts only; never credentials/direct writes.
        with host.identity.authenticated_operation(self.identity_snapshot):
            with host.database.transaction(write=False) as db:
                return db.execute("SELECT count(*) FROM mobile_social_save_receipts").fetchone()[0]

    def save(self, mutation, *, password=None):
        payload = {"mutation": mutation, "password": self.password if password is None else password}
        try:
            value = self.call("save", payload, writing=True)
            result = value.get("result")
            operation = mutation["operation"]
            valid = (value.get("operation") == operation and type(result) is dict
                and type(result.get("governance_revision")) is int
                and result["governance_revision"] == mutation["expected_governance_revision"] + 1)
            if valid and operation in {"group_create", "group_update"}:
                valid = (isinstance(result.get("group_id"), str) and len(result["group_id"]) == 30
                    and result["group_id"].startswith("PGR_") and result.get("hard_permissions") == []
                    and result.get("display_name") == mutation["display_name"]
                    and result.get("soft_prompt_description") == mutation["soft_prompt_description"]
                    and type(result.get("group_revision")) is int
                    and result["group_revision"] == mutation.get("expected_group_revision", 0) + 1)
            elif valid and operation == "group_delete":
                valid = result.get("deleted") is True and result.get("group_id") == mutation["group_id"]
            else:
                valid = False
            if not valid:
                self.write_unknown = True
                raise ProbeFailure("probe.social.original_save_result_unknown")
            return value
        finally:
            payload.pop("password", None)

    def refused(self, mutation, code=None, *, wrong_password=False):
        before = self.projection(), self.snapshot()["governance_revision"], self.receipts()
        try:
            self.save(mutation, password="wrong-social-probe-password" if wrong_password else None)
        except KnownReject as error:
            if code is not None and error.code != code:
                raise ProbeFailure("probe.social.unexpected_refusal_code") from error
            if wrong_password and not error.code.startswith(("governance_credential.", "identity.")):
                raise ProbeFailure("probe.social.password_refusal_not_native") from error
        else:
            self.write_unknown = True
            raise ProbeFailure("probe.social.protected_mutation_not_refused")
        after = self.projection(), self.snapshot()["governance_revision"], self.receipts()
        if before != after:
            self.write_unknown = True
            raise ProbeFailure("probe.social.refusal_changed_business")

    def execute(self):
        before = self.projection()
        original = self.snapshot()
        revision, receipt_count = original["governance_revision"], self.receipts()
        if any(row["display_name"] in {self.name, self.name + "-edited"} for row in before["groups"]):
            raise ProbeFailure("probe.social.fixture_name_already_exists")
        person = next((row for row in before["persons"] if row["person_id"] == original["person_id"]), None)
        if person is None or person.get("protected") is not True:
            raise ProbeFailure("probe.social.actual_protected_person_required")
        self.phase = "create"
        result = self.save(dict(operation="group_create", display_name=self.name, soft_prompt_description=self.prompt,
            hard_permissions=[], expected_governance_revision=revision))["result"]
        self.group_id, self.last_group = result["group_id"], result
        self.report["fixture_group_id"] = self.group_id
        current = next(row for row in self.rows("groups") if row["group_id"] == self.group_id)
        if current["display_name"] != self.name or current["hard_permissions"] != []:
            raise ProbeFailure("probe.social.actual_group_read_mismatch")
        self.report["checks"].append("actual_password_create_and_original_page_read")
        self.phase = "update"
        result = self.save(dict(operation="group_update", group_id=self.group_id, display_name=self.name + "-edited",
            soft_prompt_description=self.prompt + " edited", hard_permissions=[], expected_group_revision=1,
            expected_governance_revision=revision + 1))["result"]
        self.last_group = result
        update = dict(operation="group_update", group_id=self.group_id, display_name=self.name + "-edited",
            soft_prompt_description=self.prompt + " rejected", hard_permissions=[], expected_group_revision=2,
            expected_governance_revision=revision + 2)
        self.phase = "wrong_password"
        self.refused(update, wrong_password=True)
        self.phase = "group_cas"
        self.refused({**update, "expected_group_revision": 1}, "xingshi.formal.conflict")
        self.phase = "governance_cas"
        self.refused({**update, "expected_governance_revision": revision + 1}, "xingshi.formal.conflict")
        self.phase = "protected_member"
        self.refused(dict(operation="person_group_assign", target_person_id=person["person_id"],
            target_group_id=self.group_id, expected_relationship_revision=person["relationship_revision"],
            expected_governance_revision=revision + 2), "xingshi.formal.invalid_transition")
        self.report["checks"].extend(["wrong_native_password_no_business_effect", "group_cas_no_effect",
            "governance_cas_no_effect", "actual_protected_self_assignment_denied"])
        self.phase = "delete"
        self.save(dict(operation="group_delete", group_id=self.group_id, expected_group_revision=2,
            expected_governance_revision=revision + 2))
        self.deleted = True
        after, final = self.projection(), self.snapshot()
        if after != before or final["governance_revision"] != revision + 3 or self.receipts() != receipt_count + 3:
            raise ProbeFailure("probe.social.original_projection_or_receipt_mismatch")
        if final["beichen_core_enabled"] != original["beichen_core_enabled"]:
            raise ProbeFailure("probe.social.core_switch_changed")
        self.same()
        self.report.update(passed=True, fixture_group_removed=True, actual_identity_unchanged=True,
            existing_groups_people_admins_unchanged=True, consumed_original_business_receipts=3,
            governance_revision_delta=3)
        self.report["checks"].append("original_delete_receipts_and_existing_records_preserved")

    def cleanup(self):
        try:
            if self.write_unknown:
                raise ProbeFailure("probe.social.unknown_write_not_replayed")
            if self.group_id is not None and not self.deleted:
                self.same()
                groups, persons = self.rows("groups"), self.rows("persons")
                current = next((row for row in groups if row["group_id"] == self.group_id), None)
                if current is None:
                    self.deleted = True
                else:
                    def row_value(row):
                        return {key: value for key, value in row.items() if key != "governance_revision"}
                    if (row_value(current) != row_value(self.last_group)
                            or any(row["permission_group_id"] == self.group_id for row in persons)):
                        raise ProbeFailure("probe.social.fixture_cleanup_not_owned")
                    self.save(dict(operation="group_delete", group_id=self.group_id,
                        expected_group_revision=current["group_revision"],
                        expected_governance_revision=self.snapshot()["governance_revision"]))
                    self.deleted = True
            self.report["fixture_group_removed"] = self.deleted or self.group_id is None
        except Exception:
            self.report.update(passed=False, cleanup_unknown=True, fixture_group_removed=False)
        finally:
            self.password = None


def run_json(password, fixture_token):
    if (type(password) is not str or not password or len(password) > 4096
            or type(fixture_token) is not str or not _TOKEN.fullmatch(fixture_token)):
        return json.dumps({"passed": False, "error_code": "probe.social.arguments_invalid", "test_only": True})
    probe = None
    try:
        probe = _Probe(password, fixture_token)
        probe.execute()
    except Exception as error:
        code = getattr(error, "code", "probe.social.original_operation_unknown")
        if probe is None:
            return json.dumps({"passed": False, "error_code": code, "test_only": True})
        probe.report.update(passed=False, failed_phase=probe.phase,
            error_code=code if isinstance(code, str) and _CODE.fullmatch(code) else "probe.social.original_operation_unknown")
    finally:
        password = None
        if probe is not None:
            probe.cleanup()
    return json.dumps(probe.report, ensure_ascii=False, sort_keys=True)
